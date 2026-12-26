"""Deterministic plain-cell renderer for modals, wizards, and sheets.

The renderer is deliberately independent of Rich, Textual, and the Studio
theme package: it produces a fixed ``columns x rows`` grid of :class:`Cell`
objects with semantic style tokens.  Output can be emitted as:

* plain text (no escape codes, ASCII glyphs by default);
* monochrome ANSI using only bold/dim/reverse/underline attributes;
* 16-color ANSI using only standard SGR 30-37/90-97 and 40-47/100-107
  codes mapped from semantic tokens -- never literal hex colours.

Every state carries a textual cue in addition to glyph or tone: focused
controls get a ``>`` marker (or ``[>Label ]``), error banners start with
``Error:``, busy surfaces say ``Working``, empty lists say why they are empty,
and disabled buttons explain their reason.  Backdrops follow
:func:`~.backdrop.resolve_backdrop`: color tiers style outside cells as a
scrim, 16-color/mono/plain keep the background and emphasize the frame, and
masking/blanking is only applied when the backdrop requests it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Optional, Sequence

from .backdrop import (
    BackdropSpec,
    BackdropTreatment,
    RenderTier,
    resolve_backdrop,
    scrim_cells,
)
from .layout import (
    ModalGeometry,
    OverlayRect,
    modal_layout,
    sheet_rect,
)
from .models import (
    BackdropMode,
    DialogStatus,
    ModalButton,
    ModalKind,
    ModalSpec,
    ModalState,
    OverlayLayer,
)


# ---------------------------------------------------------------------------
# ANSI-16 style table (semantic tokens only; no literal hex colours)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Ansi16Style:
    """SGR attributes for one semantic token, limited to the 16-color set."""

    fg: Optional[int] = None
    bg: Optional[int] = None
    bold: bool = False
    dim: bool = False
    reverse: bool = False
    underline: bool = False

    def codes(self, *, color: bool = True) -> tuple[int, ...]:
        result: list[int] = []
        if self.bold:
            result.append(1)
        if self.dim:
            result.append(2)
        if self.underline:
            result.append(4)
        if self.reverse:
            result.append(7)
        if color:
            if self.fg is not None:
                fg = max(0, min(15, int(self.fg)))
                result.append(90 + fg - 8 if fg >= 8 else 30 + fg)
            if self.bg is not None:
                bg = max(0, min(15, int(self.bg)))
                result.append(100 + bg - 8 if bg >= 8 else 40 + bg)
        return tuple(result)

    def sgr(self, *, color: bool = True) -> str:
        codes = self.codes(color=color)
        if not codes:
            return ""
        return "\x1b[" + ";".join(str(code) for code in codes) + "m"

    def as_dict(self) -> dict[str, Any]:
        return {
            "fg": self.fg,
            "bg": self.bg,
            "bold": self.bold,
            "dim": self.dim,
            "reverse": self.reverse,
            "underline": self.underline,
        }


ANSI16_PALETTE: dict[str, Ansi16Style] = {
    "background": Ansi16Style(),
    "surface": Ansi16Style(fg=7),
    "body": Ansi16Style(fg=7),
    "title": Ansi16Style(fg=15, bold=True),
    "eyebrow": Ansi16Style(fg=14, bold=True),
    "muted": Ansi16Style(fg=8),
    "hint": Ansi16Style(fg=8),
    "help": Ansi16Style(fg=14),
    "empty": Ansi16Style(fg=8, dim=True),
    "placeholder": Ansi16Style(fg=8, dim=True),
    "accent": Ansi16Style(fg=14, bold=True),
    "primary": Ansi16Style(fg=10, bold=True),
    "success": Ansi16Style(fg=10, bold=True),
    "loading": Ansi16Style(fg=11, bold=True),
    "warning": Ansi16Style(fg=11, bold=True),
    "danger": Ansi16Style(fg=9, bold=True),
    "error": Ansi16Style(fg=9, bold=True),
    "focus": Ansi16Style(fg=0, bg=6, bold=True),
    "focus_marker": Ansi16Style(fg=14, bold=True),
    "field_focus": Ansi16Style(fg=15, bold=True),
    "border": Ansi16Style(fg=8),
    "border_strong": Ansi16Style(fg=15, bold=True),
    "border_danger": Ansi16Style(fg=9, bold=True),
    "button": Ansi16Style(fg=7),
    "button_focus": Ansi16Style(fg=0, bg=6, bold=True),
    "button_primary": Ansi16Style(fg=14, bold=True),
    "button_danger": Ansi16Style(fg=15, bg=1, bold=True),
    "disabled": Ansi16Style(fg=8, dim=True),
    "button_disabled": Ansi16Style(fg=8, dim=True),
    "rail_done": Ansi16Style(fg=10),
    "rail_current": Ansi16Style(fg=14, bold=True),
    "rail_upcoming": Ansi16Style(fg=8),
    "rail_skipped": Ansi16Style(fg=11, dim=True),
    "scrim": Ansi16Style(fg=8, bg=0, dim=True),
}


# ---------------------------------------------------------------------------
# Glyph tables (Unicode and strictly ASCII)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Glyphs:
    """Box drawing and status glyphs for one output mode."""

    tl: str = "╭"
    tr: str = "╮"
    bl: str = "╰"
    br: str = "╯"
    h: str = "─"
    v: str = "│"
    focus: str = "▸"
    close: str = "✕"
    bullet: str = "•"
    sep: str = " · "
    warn: str = "!"
    info: str = "i"
    busy: str = "◌"
    caret: str = "▏"
    up: str = "↑"
    down: str = "↓"
    ellipsis: str = "…"
    rail_done: str = "●"
    rail_current: str = "◉"
    rail_upcoming: str = "○"
    rail_skipped: str = "⊘"
    scrim: str = "░"

    @property
    def close_label(self) -> str:
        return f"[{self.close}]"


UNICODE_GLYPHS = Glyphs()

ASCII_GLYPHS = Glyphs(
    tl="+",
    tr="+",
    bl="+",
    br="+",
    h="-",
    v="|",
    focus=">",
    close="x",
    bullet="*",
    sep=" | ",
    warn="!",
    info="i",
    busy="*",
    caret="|",
    up="^",
    down="v",
    ellipsis="...",
    rail_done="*",
    rail_current=">",
    rail_upcoming="o",
    rail_skipped="~",
    scrim=":",
)


def glyphs_for(ascii_mode: bool = False) -> Glyphs:
    """Return the ASCII or Unicode glyph table."""

    return ASCII_GLYPHS if ascii_mode else UNICODE_GLYPHS


def resolve_ascii(tier: Any, ascii_mode: Optional[bool] = None) -> bool:
    """Resolve ASCII mode; plain tier defaults to ASCII-safe glyphs."""

    resolved = RenderTier.parse(tier)
    if ascii_mode is None:
        return resolved is RenderTier.PLAIN
    return bool(ascii_mode)


# ---------------------------------------------------------------------------
# Cells and screen buffer
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Cell:
    """One terminal cell with a character and semantic style token."""

    char: str = " "
    token: str = "background"
    bold: bool = False
    dim: bool = False
    reverse: bool = False
    underline: bool = False

    def style(self) -> Ansi16Style:
        base = ANSI16_PALETTE.get(self.token, ANSI16_PALETTE["body"])
        return replace(
            base,
            bold=bool(base.bold or self.bold),
            dim=bool(base.dim or self.dim),
            reverse=bool(base.reverse or self.reverse),
            underline=bool(base.underline or self.underline),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "char": self.char,
            "token": self.token,
            "bold": self.bold,
            "dim": self.dim,
            "reverse": self.reverse,
            "underline": self.underline,
        }


class CellBuffer:
    """Fixed-size grid of :class:`Cell` values with clipped drawing helpers."""

    def __init__(
        self,
        columns: int,
        rows: int,
        *,
        fill_char: str = " ",
        fill_token: str = "background",
    ) -> None:
        self.columns = max(1, int(columns))
        self.rows = max(1, int(rows))
        self._cells: list[list[Cell]] = [
            [Cell(fill_char, fill_token) for _ in range(self.columns)]
            for _ in range(self.rows)
        ]

    def snapshot(self) -> tuple[tuple[Cell, ...], ...]:
        return tuple(tuple(row) for row in self._cells)

    def fill(
        self,
        rect: OverlayRect,
        char: str = " ",
        token: str = "surface",
        *,
        bold: bool = False,
        dim: bool = False,
        reverse: bool = False,
        underline: bool = False,
    ) -> None:
        if rect.is_empty:
            return
        x0 = max(0, rect.x)
        y0 = max(0, rect.y)
        x1 = min(self.columns, rect.right)
        y1 = min(self.rows, rect.bottom)
        glyph = char[0] if char else " "
        for y in range(y0, y1):
            row = self._cells[y]
            for x in range(x0, x1):
                row[x] = Cell(glyph, token, bold, dim, reverse, underline)

    def put(
        self,
        x: int,
        y: int,
        text: str,
        token: str = "body",
        *,
        bold: bool = False,
        dim: bool = False,
        reverse: bool = False,
        underline: bool = False,
        max_width: Optional[int] = None,
    ) -> int:
        """Write *text* at ``(x, y)`` clipped to the buffer; return cells used."""

        if not text:
            return 0
        row_index = int(y)
        if row_index < 0 or row_index >= self.rows:
            return 0
        start = int(x)
        if start >= self.columns:
            return 0
        row = self._cells[row_index]
        limit: Optional[int] = None
        if max_width is not None:
            limit = max(0, int(max_width))
        if limit == 0:
            return 0
        col = start
        count = 0
        for char in str(text):
            if col >= self.columns:
                break
            if limit is not None and count >= limit:
                break
            if col >= 0:
                row[col] = Cell(char, token, bold, dim, reverse, underline)
            col += 1
            count += 1
        return max(0, min(col, self.columns) - max(start, 0))

    def draw_box(
        self,
        rect: OverlayRect,
        glyphs: Glyphs,
        *,
        title: str = "",
        border_token: str = "border",
        fill_token: str = "surface",
        title_token: str = "title",
        title_bold: bool = True,
        close_label: str = "",
        close_token: str = "muted",
        close_focused: bool = False,
    ) -> None:
        if rect.is_empty:
            return
        self.fill(rect, " ", fill_token)
        left = rect.x
        top = rect.y
        right = rect.right - 1
        bottom = rect.bottom - 1
        if rect.height >= 1:
            if rect.width >= 2:
                self.put(left, top, glyphs.tl, border_token)
                self.put(right, top, glyphs.tr, border_token)
                if rect.width > 2:
                    self.put(
                        left + 1,
                        top,
                        glyphs.h * (rect.width - 2),
                        border_token,
                        max_width=rect.width - 2,
                    )
            else:
                self.put(left, top, glyphs.v, border_token)
        if rect.height >= 2:
            if rect.width >= 2:
                self.put(left, bottom, glyphs.bl, border_token)
                self.put(right, bottom, glyphs.br, border_token)
                if rect.width > 2:
                    self.put(
                        left + 1,
                        bottom,
                        glyphs.h * (rect.width - 2),
                        border_token,
                        max_width=rect.width - 2,
                    )
            else:
                self.put(left, bottom, glyphs.v, border_token)
            for y in range(top + 1, bottom):
                self.put(left, y, glyphs.v, border_token)
                if rect.width >= 2:
                    self.put(right, y, glyphs.v, border_token)
        if title and rect.width >= 6 and rect.height >= 1:
            available = rect.width - 4 - (3 if close_label else 0)
            if available > 0:
                shown = f" {title} "[:available]
                self.put(left + 2, top, shown, title_token, bold=title_bold, max_width=available)
        if close_label and rect.width >= 6 and rect.height >= 1:
            close_x = rect.right - 4
            if close_x > left + 1:
                token = "focus" if close_focused else close_token
                self.put(
                    close_x,
                    top,
                    close_label[:3],
                    token,
                    bold=close_focused,
                    max_width=3,
                )

    def apply_backdrop(
        self,
        treatment: Optional[BackdropTreatment],
        content_rect: OverlayRect,
        *,
        mask_fill: str = " ",
    ) -> None:
        if treatment is None or treatment.mode is BackdropMode.NONE:
            return
        if not treatment.use_scrim and not treatment.blank_outside:
            return
        fill = mask_fill[0] if mask_fill else " "
        for x, y in scrim_cells(self.columns, self.rows, content_rect):
            if x < 0 or y < 0 or x >= self.columns or y >= self.rows:
                continue
            if treatment.blank_outside:
                if treatment.use_scrim:
                    self._cells[y][x] = Cell(fill, "scrim", dim=True)
                else:
                    self._cells[y][x] = Cell(fill, "background")
            elif treatment.use_scrim:
                cell = self._cells[y][x]
                self._cells[y][x] = Cell(cell.char, "scrim", dim=True)


# ---------------------------------------------------------------------------
# Render result
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RenderResult:
    """Rendered cell grid plus semantic metadata for capture/inspection."""

    columns: int
    rows: int
    cells: tuple[tuple[Cell, ...], ...]
    tier: RenderTier = RenderTier.ANSI16
    backdrop: Optional[BackdropTreatment] = None
    focus: str = ""
    title: str = ""
    kind: str = ""
    status: str = ""
    bounds: Optional[OverlayRect] = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def width(self) -> int:
        return self.columns

    @property
    def height(self) -> int:
        return self.rows

    def plain_lines(self, *, trim: bool = False) -> tuple[str, ...]:
        rows: list[str] = []
        for row in self.cells:
            cells = row
            if trim:
                last = -1
                for index, cell in enumerate(cells):
                    if cell.char != " ":
                        last = index
                cells = cells[: last + 1]
            rows.append("".join(cell.char for cell in cells))
        return tuple(rows)

    def to_lines(
        self,
        *,
        tier: Optional[Any] = None,
        trim: bool = False,
        reset: bool = True,
    ) -> tuple[str, ...]:
        """Emit plain, mono, or ANSI-16 lines according to *tier*."""

        resolved = self.tier if tier is None else RenderTier.parse(tier)
        if resolved is RenderTier.PLAIN:
            return self.plain_lines(trim=trim)
        lines: list[str] = []
        for row in self.cells:
            cells = row
            if trim:
                last = -1
                for index, cell in enumerate(cells):
                    if cell.char != " ":
                        last = index
                cells = cells[: last + 1]
            output: list[str] = []
            current_code: Optional[str] = None
            chunk: list[str] = []

            def flush(code: Optional[str], parts: list[str]) -> None:
                if not parts:
                    return
                text = "".join(parts)
                if code:
                    output.append(code)
                    output.append(text)
                    if reset:
                        output.append("\x1b[0m")
                else:
                    output.append(text)

            for cell in cells:
                style = cell.style()
                code = style.sgr(color=resolved is not RenderTier.MONO)
                if code != current_code:
                    flush(current_code, chunk)
                    chunk = []
                    current_code = code
                chunk.append(cell.char)
            flush(current_code, chunk)
            lines.append("".join(output))
        return tuple(lines)

    def to_text(self, *, tier: Optional[Any] = None, trim: bool = False) -> str:
        lines = self.to_lines(tier=tier, trim=trim)
        return "\n".join(lines) + ("\n" if lines else "")


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def strip_ansi(text: str) -> str:
    """Remove SGR escape sequences from *text*."""

    return _ANSI_RE.sub("", str(text))


# ---------------------------------------------------------------------------
# Text wrapping and line helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Run:
    text: str
    token: str = "body"
    bold: bool = False
    dim: bool = False
    reverse: bool = False
    underline: bool = False


_Line = list[_Run]


def _wrap_text(text: str, width: int) -> list[str]:
    if not text:
        return []
    raw = str(text)
    if not raw:
        return []
    limit = max(1, int(width))
    result: list[str] = []
    for paragraph in raw.splitlines():
        if not paragraph.strip():
            result.append("")
            continue
        current = ""
        for word in paragraph.split():
            candidate = word if not current else f"{current} {word}"
            if len(candidate) <= limit:
                current = candidate
                continue
            if current:
                result.append(current)
                current = ""
            while len(word) > limit:
                result.append(word[:limit])
                word = word[limit:]
            current = word
        if current:
            result.append(current)
    return result


def _text_line(text: str, token: str = "body", **flags: bool) -> _Line:
    if not text:
        return []
    return [_Run(text, token, **flags)]


def _wrapped_lines(
    text: str,
    width: int,
    token: str = "body",
    *,
    indent: str = "",
    **flags: bool,
) -> list[_Line]:
    if not text:
        return []
    pad = str(indent)
    available = max(1, int(width) - len(pad))
    lines: list[_Line] = []
    for index, part in enumerate(_wrap_text(text, available)):
        prefix = pad if index == 0 else " " * len(pad)
        if part:
            lines.append([_Run(prefix + part, token, **flags)])
        elif prefix:
            lines.append([_Run(prefix, token, **flags)])
        else:
            lines.append([])
    return lines


def _button_label_text(button: ModalButton) -> str:
    shown = getattr(button, "display_label", None)
    if not shown:
        shown = getattr(button, "label", "") or getattr(button, "value", "")
    return str(shown or "")


def _button_text(button: ModalButton, focused: bool) -> str:
    label = _button_label_text(button)
    if focused:
        return f"[>{label} ]"
    return f"[ {label} ]"


def _real_label(button: ModalButton) -> str:
    return str(getattr(button, "label", "") or getattr(button, "value", "") or "")


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------


def _regions_for_frame(frame: OverlayRect, spec: ModalSpec) -> ModalGeometry:
    """Recompute inner regions/buttons for an explicit outer frame."""

    if frame.is_empty:
        empty = OverlayRect(frame.x, frame.y, 0, 0)
        return ModalGeometry(frame=frame, body=empty, footer=empty)
    inner_x = frame.x + 2
    inner_width = max(0, frame.width - 4)
    if frame.height >= 4:
        footer_y = frame.bottom - 2
        footer_height = 1
    else:
        footer_y = max(frame.y, frame.bottom - 1)
        footer_height = 0
    footer = OverlayRect(inner_x, footer_y, inner_width, footer_height)
    body_top = frame.y + 1
    body_bottom = footer_y if footer_height else max(body_top, frame.bottom - 1)
    body_height = max(0, body_bottom - body_top)
    body = OverlayRect(inner_x, body_top, inner_width, body_height)
    buttons: dict[str, OverlayRect] = {}
    cursor_right = frame.right - 2
    for button in reversed(tuple(spec.buttons or ())):
        width = len(_button_text(button, False))
        x = cursor_right - width
        if x < inner_x:
            break
        buttons[str(button.value)] = OverlayRect(x, footer_y, width, footer_height)
        cursor_right = x - 1
    close_rect = None
    if frame.width >= 6 and frame.height >= 2:
        close_rect = OverlayRect(frame.right - 4, frame.y, 3, 1)
    return ModalGeometry(
        frame=frame,
        body=body,
        footer=footer,
        input_rect=None,
        buttons=buttons,
        close_rect=close_rect,
    )


# ---------------------------------------------------------------------------
# Coercion of public render targets
# ---------------------------------------------------------------------------


def _coerce_modal(target: Any) -> tuple[ModalSpec, ModalState]:
    if isinstance(target, ModalState):
        return target.spec, target
    if isinstance(target, ModalSpec):
        return target, ModalState(spec=target)
    state = getattr(target, "state", None)
    if isinstance(state, ModalState):
        return state.spec, state
    to_spec = getattr(target, "to_modal_spec", None)
    if callable(to_spec):
        spec = to_spec()
        if isinstance(spec, ModalSpec):
            return spec, ModalState(spec=spec)
    spec_attr = getattr(target, "spec", None)
    if isinstance(spec_attr, ModalSpec):
        return spec_attr, ModalState(spec=spec_attr)
    raise TypeError(
        "render_modal expects ModalSpec, ModalState, or a dialog controller"
    )


# ---------------------------------------------------------------------------
# Content line construction
# ---------------------------------------------------------------------------


def _item_text(item: Any) -> str:
    if isinstance(item, Mapping):
        title = item.get("title") or item.get("label") or item.get("name") or ""
        body = item.get("body") or item.get("detail") or item.get("text") or item.get("description") or ""
        meta = item.get("meta") or item.get("severity") or item.get("status") or ""
        parts = [str(part) for part in (title, body, meta) if str(part or "").strip()]
        if parts:
            return " - ".join(parts)
        return ""
    return str(item)


def _rail_lines(
    rail: Sequence[Any],
    width: int,
    glyphs: Glyphs,
) -> list[_Line]:
    entries: list[tuple[str, str, str]] = []
    for index, entry in enumerate(rail):
        if isinstance(entry, Mapping):
            title = str(entry.get("title") or entry.get("id") or "")
            state = str(entry.get("state") or "upcoming")
            position = str(entry.get("position") or index + 1)
        else:
            title = str(getattr(entry, "title", "") or getattr(entry, "id", ""))
            state = str(getattr(entry, "state", "") or "upcoming")
            position = str(getattr(entry, "position", "") or index + 1)
        marker = {
            "done": glyphs.rail_done,
            "current": glyphs.rail_current,
            "skipped": glyphs.rail_skipped,
        }.get(state, glyphs.rail_upcoming)
        token = {
            "done": "rail_done",
            "current": "rail_current",
            "skipped": "rail_skipped",
        }.get(state, "rail_upcoming")
        label = f"{marker} {position} {title} ({state})"
        entries.append((label, token, state))
    if not entries:
        return []
    lines: list[_Line] = []
    current: _Line = []
    used = 0
    sep = glyphs.sep
    sep_len = len(sep)
    for label, token, state in entries:
        piece_len = len(label)
        needed = piece_len if not current else piece_len + sep_len
        if current and used + needed > width:
            lines.append(current)
            current = []
            used = 0
            needed = piece_len
        if current:
            current.append(_Run(sep, "hint"))
            used += sep_len
        flags = {"bold": state == "current"}
        current.append(_Run(label, token, **flags))
        used += piece_len
    if current:
        lines.append(current)
    return lines


def _field_lines(
    item: Mapping[str, Any],
    width: int,
    state: ModalState,
    focus: str,
    glyphs: Glyphs,
    *,
    only_field: bool = False,
) -> list[_Line]:
    key = str(item.get("key") or "")
    label = str(item.get("label") or key or "Field")
    value = str(item.get("value") or "")
    placeholder = str(item.get("placeholder") or "")
    help_text = str(item.get("help") or "")
    required = bool(item.get("required"))
    disabled = bool(item.get("disabled"))
    disabled_reason = str(item.get("disabled_reason") or "unavailable")
    error = str(item.get("error") or "")
    field_focus = "field:" + key
    focused = bool(item.get("focused"))
    if focus == field_focus:
        focused = True
    elif focus == "input" and only_field:
        focused = True
    if disabled:
        focused = False
    lines: list[_Line] = []

    marker = glyphs.focus + " " if focused else "  "
    label_parts: _Line = [_Run(marker, "focus_marker" if focused else "muted", bold=focused)]
    label_token = "disabled" if disabled else ("field_focus" if focused else "body")
    label_parts.append(_Run(label, label_token, bold=focused or not disabled))
    if required:
        label_parts.append(_Run(" (required)", "muted"))
    else:
        label_parts.append(_Run(" (optional)", "muted"))
    if disabled:
        label_parts.append(_Run(f" (disabled: {disabled_reason})", "muted"))
    cursor_override = item.get("cursor")
    lines.append(label_parts)

    indent = "  "
    value_line: _Line = [_Run(indent, "muted")]
    if disabled:
        shown = value or placeholder
        if shown:
            value_line.append(_Run(shown, "disabled", dim=True))
        else:
            value_line.append(_Run("(empty)", "disabled", dim=True))
        lines.append(value_line)
    elif focused:
        raw_cursor = cursor_override if cursor_override is not None else state.cursor
        cursor = max(0, min(int(raw_cursor or len(value)), len(value)))
        if value:
            before = value[:cursor]
            after = value[cursor:]
            if before:
                value_line.append(_Run(before, "field_focus"))
            value_line.append(_Run(glyphs.caret, "field_focus", bold=True, reverse=True))
            if after:
                value_line.append(_Run(after, "body"))
        else:
            value_line.append(_Run(glyphs.caret, "field_focus", bold=True, reverse=True))
            value_line.append(
                _Run(
                    placeholder or f"Type here{glyphs.ellipsis}",
                    "placeholder",
                    dim=True,
                )
            )
        lines.append(value_line)
    else:
        if value:
            value_line.append(_Run(value, "body"))
        else:
            value_line.append(_Run(placeholder or "(empty)", "placeholder", dim=True))
        lines.append(value_line)

    if help_text:
        lines.extend(
            _wrapped_lines(help_text, width, "hint", indent="    ")
        )
    if error:
        lines.extend(
            _wrapped_lines(
                f"{glyphs.warn} {error}",
                width,
                "error",
                indent="    ",
                bold=True,
            )
        )
    return lines


def _build_content_lines(
    spec: ModalSpec,
    state: ModalState,
    width: int,
    glyphs: Glyphs,
    meta: Mapping[str, Any],
    *,
    items: Optional[Iterable[Any]] = None,
) -> list[_Line]:
    lines: list[_Line] = []
    focus = state.focus or spec.resolved_default_focus

    # Eyebrow / progress ------------------------------------------------
    eyebrow = str(spec.eyebrow or "").strip()
    if eyebrow:
        lines.extend(_wrapped_lines(eyebrow.upper(), width, "eyebrow", bold=True))
    rail = meta.get("wizard_rail")
    if isinstance(rail, Sequence) and not isinstance(rail, (str, bytes)) and rail:
        lines.extend(_rail_lines(rail, width, glyphs))
    elif "step_index" in meta and "step_count" in meta:
        try:
            step_number = int(meta.get("step_index", 0)) + 1
            step_total = int(meta.get("step_count", 0))
        except (TypeError, ValueError):
            step_number = 0
            step_total = 0
        if step_total > 0 and f"step {step_number}" not in eyebrow.lower():
            lines.append(
                _text_line(f"Step {step_number} of {step_total}", "eyebrow", bold=True)
            )

    filter_text = str(state.filter_text or "").strip()
    if filter_text:
        lines.extend(
            _wrapped_lines(f"Filter: {filter_text}", width, "accent", bold=True)
        )

    # Status banners ----------------------------------------------------
    busy = bool(state.is_busy)
    if busy:
        loading = (
            str(state.loading_text or "").strip()
            or str(spec.loading_text or "").strip()
            or str(spec.busy_label or "").strip()
            or f"Working{glyphs.ellipsis}"
        )
        if not loading.lower().startswith("working"):
            loading = f"Working: {loading}"
        lines.extend(
            _wrapped_lines(
                f"{glyphs.busy} {loading}",
                width,
                "loading",
                bold=True,
            )
        )

    error_text = str(state.error or spec.error or "").strip()
    error_code = str(state.error_code or spec.error_code or "").strip()
    if error_text:
        shown_error = error_text
        if "error" not in shown_error.lower():
            shown_error = f"Error: {shown_error}"
        if error_code:
            shown_error = f"{shown_error} [{error_code}]"
        lines.extend(
            _wrapped_lines(
                f"{glyphs.warn} {shown_error}",
                width,
                "error",
                bold=True,
            )
        )

    # Body / consequence / reversibility --------------------------------
    body_text = str(spec.body or "")
    body_lines = _wrapped_lines(body_text, width, "body")
    lines.extend(body_lines)

    consequence = str(getattr(spec, "consequence", "") or "").strip()
    if consequence and consequence.lower() not in body_text.lower():
        lines.extend(
            _wrapped_lines(
                f"{glyphs.warn} Consequence: {consequence}",
                width,
                "warning",
                bold=True,
            )
        )

    reversible = getattr(spec, "reversible", None)
    if reversible is True:
        note = "This action can be reversed."
        if note.lower() not in body_text.lower():
            lines.extend(_wrapped_lines(note, width, "hint"))
    elif reversible is False:
        note = "This action cannot be undone."
        if note.lower() not in body_text.lower():
            lines.extend(
                _wrapped_lines(note, width, "warning", bold=True)
            )

    # Items (help entries, notifications, lists) -------------------------
    source_items: Any = items
    if source_items is None:
        for key in ("items", "entries", "results"):
            if key in meta:
                source_items = meta.get(key)
                break
    item_lines: list[_Line] = []
    if source_items is not None and not isinstance(source_items, (str, bytes)):
        if isinstance(source_items, Mapping):
            raw_items: list[Any] = list(source_items.values())
        else:
            raw_items = list(source_items)
        selected = meta.get("selected_index", meta.get("selected"))
        try:
            selected_index = int(selected) if selected is not None else -1
        except (TypeError, ValueError):
            selected_index = -1
        for index, item in enumerate(raw_items):
            text = _item_text(item)
            if not text:
                continue
            chosen = index == selected_index
            marker = f"{glyphs.focus} " if chosen else "  "
            wrapped = _wrapped_lines(
                text,
                width,
                "focus" if chosen else "body",
                indent="",
                bold=chosen,
            )
            if not wrapped:
                continue
            first = wrapped[0]
            item_lines.append([_Run(marker, "focus_marker" if chosen else "muted")] + first)
            for continuation in wrapped[1:]:
                item_lines.append([_Run("  ", "muted")] + continuation)
    if item_lines:
        if lines and lines[-1]:
            lines.append([])
        lines.extend(item_lines)

    # Wizard fields ------------------------------------------------------
    fields_meta = meta.get("wizard_fields")
    has_fields = (
        isinstance(fields_meta, Sequence)
        and not isinstance(fields_meta, (str, bytes))
        and len(fields_meta) > 0
    )
    field_errors_summary = 0
    if has_fields:
        field_list = list(fields_meta)
        only_field = len(field_list) == 1
        for item in field_list:
            if isinstance(item, Mapping) and str(item.get("error") or "").strip():
                field_errors_summary += 1
        if field_errors_summary and not error_text:
            lines.extend(
                _wrapped_lines(
                    f"{glyphs.warn} Error: {field_errors_summary} field(s) need attention",
                    width,
                    "error",
                    bold=True,
                )
            )
        if lines and lines[-1]:
            lines.append([])
        for index, item in enumerate(field_list):
            if not isinstance(item, Mapping):
                continue
            lines.extend(
                _field_lines(
                    item,
                    width,
                    state,
                    focus,
                    glyphs,
                    only_field=only_field,
                )
            )
            # A field error from the wizard controller may not populate
            # state.input_error for multi-field steps; keep its banner
            # accurate without duplicating the top-level error.
            if index < len(field_list) - 1:
                lines.append([])

    # Single-field input -------------------------------------------------
    elif spec.has_input:
        input_focused = focus == "input"
        value = str(state.input_value or spec.input_value or "")
        cursor = max(0, min(int(state.cursor or len(value)), len(value)))
        label_text = str(spec.input_label or "Value")
        label_parts: _Line = [
            _Run(
                glyphs.focus + " " if input_focused else "  ",
                "focus_marker" if input_focused else "muted",
                bold=input_focused,
            ),
            _Run(
                label_text,
                "field_focus" if input_focused else "body",
                bold=True,
            ),
            _Run(
                " (required)" if spec.input_required else " (optional)",
                "muted",
            ),
        ]
        if lines and lines[-1]:
            lines.append([])
        lines.append(label_parts)
        value_parts: _Line = [_Run("  ", "muted")]
        if input_focused:
            if value:
                before = value[:cursor]
                after = value[cursor:]
                if before:
                    value_parts.append(_Run(before, "field_focus"))
                value_parts.append(
                    _Run(glyphs.caret, "field_focus", bold=True, reverse=True)
                )
                if after:
                    value_parts.append(_Run(after, "body"))
            else:
                value_parts.append(
                    _Run(glyphs.caret, "field_focus", bold=True, reverse=True)
                )
                value_parts.append(
                    _Run(
                        str(spec.input_placeholder or f"Type here{glyphs.ellipsis}"),
                        "placeholder",
                        dim=True,
                    )
                )
        else:
            if value:
                value_parts.append(_Run(value, "body"))
            else:
                value_parts.append(
                    _Run(
                        str(spec.input_placeholder or "(empty)"),
                        "placeholder",
                        dim=True,
                    )
                )
        lines.append(value_parts)
        input_error = str(state.input_error or spec.input_error or "").strip()
        if input_error:
            lines.extend(
                _wrapped_lines(
                    f"{glyphs.warn} {input_error}",
                    width,
                    "error",
                    indent="    ",
                    bold=True,
                )
            )
        input_help = str(spec.input_help or "").strip()
        if input_help:
            lines.extend(
                _wrapped_lines(input_help, width, "hint", indent="    ")
            )

    # Empty state --------------------------------------------------------
    has_content = bool(
        body_text.strip()
        or consequence
        or item_lines
        or has_fields
        or (spec.has_input and True)
        or (reversible is not None)
    )
    empty_present = any(
        bool(meta.get(key)) for key in ("sheet_empty_text", "empty_text", "empty")
    )
    empty_kinds = {
        ModalKind.NOTIFICATIONS.value,
        ModalKind.HELP.value,
        ModalKind.SHEET.value,
        ModalKind.DRAWER.value,
    }
    if not has_content and not busy and not error_text and (
        spec.empty_text or empty_present or spec.kind in empty_kinds
    ):
        default_empty = {
            ModalKind.NOTIFICATIONS.value: "No notifications",
            ModalKind.HELP.value: "No matching entries",
            ModalKind.SHEET.value: "Nothing to show yet",
            ModalKind.DRAWER.value: "Nothing to show yet",
        }.get(spec.kind, "Nothing to show yet")
        shown_empty = (
            str(spec.empty_text or "").strip()
            or str(meta.get("sheet_empty_text") or "").strip()
            or str(meta.get("empty_text") or "").strip()
            or (str(meta.get("empty")) if isinstance(meta.get("empty"), str) else "")
            or default_empty
        )
        if lines and lines[-1]:
            lines.append([])
        lines.extend(_wrapped_lines(shown_empty, width, "empty", dim=True))

    # Inline help / hints ------------------------------------------------
    hint_text = str(meta.get("hint") or "").strip()
    help_text = str(spec.help_text or "").strip()
    if hint_text:
        lines.extend(
            _wrapped_lines(
                f"{glyphs.bullet} {hint_text}",
                width,
                "hint",
            )
        )
    if help_text and help_text.casefold() != hint_text.casefold():
        lines.extend(
            _wrapped_lines(
                f"Help: {help_text}",
                width,
                "help",
            )
        )

    # Disabled button explanations ---------------------------------------
    if not busy:
        for button in spec.buttons or ():
            if not button.disabled:
                continue
            reason = str(button.disabled_reason or "unavailable").strip()
            lines.extend(
                _wrapped_lines(
                    f"{_real_label(button)} is disabled: {reason}",
                    width,
                    "disabled",
                    dim=True,
                )
            )

    return lines


# ---------------------------------------------------------------------------
# Frame drawing
# ---------------------------------------------------------------------------


def _paint_background(buffer: CellBuffer, background: Optional[Sequence[str]]) -> None:
    if not background:
        return
    for y, line in enumerate(list(background)[: buffer.rows]):
        text = str(line).rstrip("\n")
        if text:
            buffer.put(0, y, text, "background", max_width=buffer.columns)


def _draw_footer(
    buffer: CellBuffer,
    geometry: ModalGeometry,
    spec: ModalSpec,
    state: ModalState,
    glyphs: Glyphs,
    focus: str,
) -> None:
    footer = geometry.footer
    if footer.is_empty or footer.height <= 0:
        return
    cursor_right = footer.right
    leftmost = footer.right
    for button in reversed(tuple(spec.buttons or ())):
        label = _button_label_text(button)
        focused = (not button.disabled) and button.value == focus
        text = _button_text(button, focused)
        width = len(text)
        x = cursor_right - width
        if x < footer.x:
            break
        if button.disabled:
            token = "button_disabled"
            focused = False
        elif focused and button.danger:
            token = "button_danger"
        elif focused:
            token = "button_focus"
        elif button.primary:
            token = "button_primary"
        elif button.danger:
            token = "danger"
        else:
            token = "button"
        buffer.put(
            x,
            footer.y,
            text,
            token,
            bold=focused or button.primary or button.danger,
            dim=button.disabled,
            max_width=width,
        )
        leftmost = x
        cursor_right = x - 1

    hints = spec.footer_hints or ()
    if hints and footer.width > 0:
        hint_text = glyphs.sep.join(f"{key} {label}" for key, label in hints)
        if leftmost < footer.right:
            available = max(0, leftmost - footer.x - 2)
        else:
            available = footer.width
        if available > 0 and hint_text:
            buffer.put(
                footer.x,
                footer.y,
                hint_text,
                "hint",
                max_width=available,
            )


def _render_state(
    state: ModalState,
    frame: OverlayRect,
    columns: int,
    rows: int,
    *,
    tier: RenderTier,
    ascii_mode: bool,
    reduced_motion: bool,
    background: Optional[Sequence[str]] = None,
    items: Optional[Iterable[Any]] = None,
    extra_meta: Optional[Mapping[str, Any]] = None,
) -> RenderResult:
    spec = state.spec
    columns = max(1, int(columns))
    rows = max(1, int(rows))
    bounds = OverlayRect(0, 0, columns, rows)
    frame = frame.clip(bounds)
    glyphs = glyphs_for(ascii_mode)
    meta: dict[str, Any] = dict(spec.meta or {})
    if extra_meta:
        meta.update(extra_meta)
    focus = state.focus or spec.resolved_default_focus

    buffer = CellBuffer(columns, rows)
    _paint_background(buffer, background)

    backdrop_mode = spec.backdrop
    risk_kind = bool(
        spec.danger
        or spec.kind in (ModalKind.ERROR.value,)
        or state.status is DialogStatus.ERROR
        or state.error
        or spec.error
    )
    block_input = bool(spec.layer.traps_focus or backdrop_mode is not BackdropMode.NONE)
    request = BackdropSpec(
        mode=backdrop_mode,
        label=spec.aria_label or spec.title or "Dialog open",
        block_input=block_input,
        mask_outside=bool(meta.get("mask_outside", False)),
    )
    treatment = resolve_backdrop(
        request,
        tier=tier,
        ascii_mode=ascii_mode,
        reduced_motion=reduced_motion,
        focus_trapped=bool(
            spec.layer.traps_focus or backdrop_mode is not BackdropMode.NONE
        ),
    )
    buffer.apply_backdrop(treatment, frame)

    border_token = "border_danger" if risk_kind else (
        "border_strong" if treatment.use_border_emphasis else "border"
    )
    title_token = "danger" if risk_kind else "title"
    close_label = ""
    close_focused = False
    if spec.dismissible and frame.width >= 6 and frame.height >= 2:
        close_label = glyphs.close_label
        close_focused = focus == "close" or state.hover == "close"
    buffer.draw_box(
        frame,
        glyphs,
        title=str(spec.title or ""),
        border_token=border_token,
        fill_token="surface",
        title_token=title_token,
        title_bold=True,
        close_label=close_label,
        close_token="muted",
        close_focused=close_focused,
    )

    geometry = _regions_for_frame(frame, spec)
    body = geometry.body
    if not body.is_empty and body.width > 0 and body.height > 0:
        lines = _build_content_lines(
            spec,
            state,
            body.width,
            glyphs,
            meta,
            items=items,
        )
        height = body.height
        scroll = max(0, min(int(state.scroll or 0), max(0, len(lines) - height)))
        visible = lines[scroll : scroll + height]
        for index, runs in enumerate(visible):
            y = body.y + index
            x_cursor = body.x
            used = 0
            for run in runs:
                if not run.text:
                    continue
                remaining = body.width - used
                if remaining <= 0:
                    break
                wrote = buffer.put(
                    x_cursor,
                    y,
                    run.text,
                    run.token,
                    bold=run.bold,
                    dim=run.dim,
                    reverse=run.reverse,
                    underline=run.underline,
                    max_width=remaining,
                )
                x_cursor += wrote
                used += wrote
        if scroll > 0:
            label = f"{glyphs.up} more"
            x = body.right - len(label)
            if x >= body.x:
                buffer.put(x, body.y, label, "hint", dim=True, max_width=len(label))
        if scroll + height < len(lines):
            label = f"{glyphs.down} more"
            x = body.right - len(label)
            y = body.bottom - 1
            if x >= body.x:
                buffer.put(x, y, label, "hint", dim=True, max_width=len(label))

    _draw_footer(buffer, geometry, spec, state, glyphs, focus)

    status = state.status
    status_text = status.value if isinstance(status, DialogStatus) else str(status or "")
    if state.is_busy:
        status_text = DialogStatus.BUSY.value
    elif str(state.error or spec.error or "").strip():
        status_text = DialogStatus.ERROR.value

    return RenderResult(
        columns=columns,
        rows=rows,
        cells=buffer.snapshot(),
        tier=tier,
        backdrop=treatment,
        focus=focus,
        title=str(spec.title or ""),
        kind=str(spec.kind or ""),
        status=status_text,
        bounds=frame,
        meta={
            "busy": bool(state.is_busy),
            "error": str(state.error or spec.error or ""),
            "error_code": str(state.error_code or spec.error_code or ""),
            "help_visible": bool(state.help_visible),
            "scroll": int(state.scroll or 0),
            "step_index": meta.get("step_index"),
            "step_count": meta.get("step_count"),
            "backdrop": treatment.as_dict() if treatment is not None else None,
        },
    )


def _blank_result(
    columns: int,
    rows: int,
    *,
    tier: RenderTier,
    background: Optional[Sequence[str]] = None,
) -> RenderResult:
    columns = max(1, int(columns))
    rows = max(1, int(rows))
    buffer = CellBuffer(columns, rows)
    _paint_background(buffer, background)
    return RenderResult(
        columns=columns,
        rows=rows,
        cells=buffer.snapshot(),
        tier=tier,
        backdrop=None,
        focus="",
        title="",
        kind="",
        status="",
        bounds=None,
        meta={},
    )


# ---------------------------------------------------------------------------
# Public renderers
# ---------------------------------------------------------------------------


def render_modal(
    target: Any,
    columns: int,
    rows: int,
    *,
    tier: Any = RenderTier.ANSI16,
    ascii_mode: Optional[bool] = None,
    reduced_motion: bool = False,
    background: Optional[Sequence[str]] = None,
    items: Optional[Iterable[Any]] = None,
    extra_meta: Optional[Mapping[str, Any]] = None,
) -> RenderResult:
    """Render a modal/confirm/prompt/help/notifications surface to cells."""

    resolved_tier = RenderTier.parse(tier)
    use_ascii = resolve_ascii(resolved_tier, ascii_mode)
    # Controller delegates keep their specialized geometry/state adapters.
    if hasattr(target, "step_rail") and hasattr(target, "current_step"):
        from .wizard import WizardController

        if isinstance(target, WizardController):
            return render_wizard(
                target,
                columns,
                rows,
                tier=resolved_tier,
                ascii_mode=ascii_mode,
                reduced_motion=reduced_motion,
                background=background,
                items=items,
                extra_meta=extra_meta,
            )
    if hasattr(target, "backdrop_request") and hasattr(target, "side") and hasattr(target, "to_modal_spec"):
        from .sheet import SheetController

        if isinstance(target, SheetController):
            return render_sheet(
                target,
                columns,
                rows,
                tier=resolved_tier,
                ascii_mode=ascii_mode,
                reduced_motion=reduced_motion,
                background=background,
                items=items,
                extra_meta=extra_meta,
            )

    spec, state = _coerce_modal(target)
    cols = max(1, int(columns))
    total_rows = max(1, int(rows))
    geometry = modal_layout(cols, total_rows, spec)
    return _render_state(
        state,
        geometry.frame,
        cols,
        total_rows,
        tier=resolved_tier,
        ascii_mode=use_ascii,
        reduced_motion=bool(reduced_motion),
        background=background,
        items=items,
        extra_meta=extra_meta,
    )


def render_wizard(
    target: Any,
    columns: int,
    rows: int,
    *,
    tier: Any = RenderTier.ANSI16,
    ascii_mode: Optional[bool] = None,
    reduced_motion: bool = False,
    background: Optional[Sequence[str]] = None,
    items: Optional[Iterable[Any]] = None,
    extra_meta: Optional[Mapping[str, Any]] = None,
) -> RenderResult:
    """Render a :class:`~.wizard.WizardController` or :class:`~.wizard.WizardSpec`."""

    from .wizard import WizardController, WizardSpec

    resolved_tier = RenderTier.parse(tier)
    use_ascii = resolve_ascii(resolved_tier, ascii_mode)
    if isinstance(target, WizardSpec):
        controller = WizardController(target)
    elif isinstance(target, WizardController):
        controller = target
    else:
        return render_modal(
            target,
            columns,
            rows,
            tier=resolved_tier,
            ascii_mode=ascii_mode,
            reduced_motion=reduced_motion,
            background=background,
            items=items,
            extra_meta=extra_meta,
        )

    spec = controller.to_modal_spec()
    meta = dict(spec.meta or {})
    meta["wizard_rail"] = controller.step_rail()
    fields_meta = meta.get("wizard_fields")
    if isinstance(fields_meta, Sequence) and not isinstance(fields_meta, (str, bytes)):
        cursors = getattr(controller, "_cursors", {}) or {}
        enriched: list[dict[str, Any]] = []
        for item in fields_meta:
            if isinstance(item, Mapping):
                copy = dict(item)
                key = str(copy.get("key") or "")
                if key in cursors:
                    copy["cursor"] = int(cursors.get(key) or 0)
                enriched.append(copy)
            else:
                enriched.append(item)
        meta["wizard_fields"] = enriched
    spec = replace(spec, meta=meta)

    manager = getattr(controller, "manager", None)
    active: Optional[ModalState] = None
    if manager is not None:
        candidate = getattr(manager, "active", None)
        if isinstance(candidate, ModalState):
            active = candidate

    step = controller.current_step
    enabled = [field for field in step.fields if not field.disabled]
    focus = ""
    if active is not None and active.focus:
        focus = active.focus
    elif len(enabled) == 1 and len(step.fields) == 1:
        focus = "input"
    elif enabled:
        focus = "field:" + enabled[0].key
    else:
        focus = spec.resolved_default_focus

    input_value = ""
    input_error = ""
    cursor = 0
    if len(enabled) == 1 and len(step.fields) == 1:
        only = enabled[0]
        input_value = controller.state.values.get(only.key, only.value)
        input_error = controller.state.field_errors.get(only.key, "")
        cursor = len(input_value)
    if active is not None:
        cursor = max(0, int(active.cursor or 0))

    state = ModalState(
        spec=spec,
        focus=focus,
        input_value=input_value,
        input_error=input_error,
        cursor=cursor,
        scroll=active.scroll if active is not None else 0,
        status=controller.state.status,
        busy=controller.state.busy,
        error=controller.state.error or controller.state.step_error,
        error_code=controller.state.error_code,
        help_visible=bool(active.help_visible) if active is not None else False,
        filter_text=str(active.filter_text) if active is not None else "",
        hover=str(active.hover) if active is not None else "",
        loading_text=controller.state.loading_text,
    )
    cols = max(1, int(columns))
    total_rows = max(1, int(rows))
    geometry = modal_layout(cols, total_rows, spec)
    return _render_state(
        state,
        geometry.frame,
        cols,
        total_rows,
        tier=resolved_tier,
        ascii_mode=use_ascii,
        reduced_motion=bool(reduced_motion),
        background=background,
        items=items,
        extra_meta=extra_meta,
    )


def render_sheet(
    target: Any,
    columns: int,
    rows: int,
    *,
    tier: Any = RenderTier.ANSI16,
    ascii_mode: Optional[bool] = None,
    reduced_motion: bool = False,
    background: Optional[Sequence[str]] = None,
    items: Optional[Iterable[Any]] = None,
    extra_meta: Optional[Mapping[str, Any]] = None,
) -> RenderResult:
    """Render a sheet/drawer controller or declarative :class:`SheetSpec`."""

    from .sheet import SheetController, SheetSpec

    resolved_tier = RenderTier.parse(tier)
    use_ascii = resolve_ascii(resolved_tier, ascii_mode)
    cols = max(1, int(columns))
    total_rows = max(1, int(rows))

    if isinstance(target, SheetSpec):
        controller = SheetController(target)
        controller.state.open = True
    elif isinstance(target, SheetController):
        controller = target
    else:
        if isinstance(target, (ModalSpec, ModalState)):
            return render_modal(
                target,
                cols,
                total_rows,
                tier=resolved_tier,
                ascii_mode=ascii_mode,
                reduced_motion=reduced_motion,
                background=background,
                items=items,
                extra_meta=extra_meta,
            )
        return render_modal(
            target,
            cols,
            total_rows,
            tier=resolved_tier,
            ascii_mode=ascii_mode,
            reduced_motion=reduced_motion,
            background=background,
            items=items,
            extra_meta=extra_meta,
        )

    if not controller.state.open:
        return _blank_result(cols, total_rows, tier=resolved_tier, background=background)

    spec = controller.to_modal_spec()
    sheet_state = controller.state
    focus = "close" if spec.dismissible else "body"
    state = ModalState(
        spec=spec,
        focus=focus,
        scroll=sheet_state.scroll,
        status=sheet_state.status,
        busy=sheet_state.busy,
        error=sheet_state.error,
        error_code=sheet_state.error_code,
        loading_text=sheet_state.loading_text,
        hover=sheet_state.hover,
    )
    frame = sheet_rect(
        cols,
        total_rows,
        controller.spec.side.value,
        controller.state.size,
        mode=controller.spec.mode.value,
        min_size=controller.spec.min_size,
        max_size=controller.spec.max_size,
    )
    return _render_state(
        state,
        frame,
        cols,
        total_rows,
        tier=resolved_tier,
        ascii_mode=use_ascii,
        reduced_motion=bool(reduced_motion),
        background=background,
        items=items,
        extra_meta=extra_meta,
    )


def render_overlay(
    overlay_manager: Any,
    columns: int,
    rows: int,
    *,
    tier: Any = RenderTier.ANSI16,
    ascii_mode: Optional[bool] = None,
    reduced_motion: bool = False,
    background: Optional[Sequence[str]] = None,
    items: Optional[Iterable[Any]] = None,
) -> RenderResult:
    """Render the highest interactive layer registered with an overlay manager."""

    resolved_tier = RenderTier.parse(tier)
    cols = max(1, int(columns))
    total_rows = max(1, int(rows))
    entry = getattr(overlay_manager, "top_interactive", None)
    if entry is None:
        return _blank_result(cols, total_rows, tier=resolved_tier, background=background)
    manager = getattr(entry, "manager", None)
    if manager is not None and getattr(manager, "is_open", False):
        return render_modal(
            manager.active,
            cols,
            total_rows,
            tier=resolved_tier,
            ascii_mode=ascii_mode,
            reduced_motion=reduced_motion,
            background=background,
            items=items,
        )
    sheet = getattr(entry, "sheet", None)
    if sheet is not None:
        return render_sheet(
            sheet,
            cols,
            total_rows,
            tier=resolved_tier,
            ascii_mode=ascii_mode,
            reduced_motion=reduced_motion,
            background=background,
            items=items,
        )
    controller = getattr(entry, "controller", None)
    if controller is not None:
        try:
            return render_modal(
                controller,
                cols,
                total_rows,
                tier=resolved_tier,
                ascii_mode=ascii_mode,
                reduced_motion=reduced_motion,
                background=background,
                items=items,
            )
        except TypeError:
            pass
    data = dict(getattr(entry, "data", {}) or {})
    placeholder = ModalSpec(
        kind="custom",
        title=str(getattr(entry, "kind", "") or getattr(entry, "id", "") or "Overlay"),
        body=str(data.get("body") or data.get("text") or ""),
        buttons=(ModalButton("Close", "close", primary=True),),
        default_focus="close",
        layer=getattr(entry, "layer", None) or OverlayLayer.MODAL,
        backdrop=getattr(getattr(entry, "backdrop", None), "mode", BackdropMode.NONE),
    )
    return render_modal(
        ModalState(spec=placeholder),
        cols,
        total_rows,
        tier=resolved_tier,
        ascii_mode=ascii_mode,
        reduced_motion=reduced_motion,
        background=background,
        items=items,
    )


__all__ = [
    "ANSI16_PALETTE",
    "ASCII_GLYPHS",
    "Ansi16Style",
    "Cell",
    "CellBuffer",
    "Glyphs",
    "RenderResult",
    "RenderTier",
    "UNICODE_GLYPHS",
    "glyphs_for",
    "render_modal",
    "render_overlay",
    "render_sheet",
    "render_wizard",
    "resolve_ascii",
    "strip_ansi",
]
