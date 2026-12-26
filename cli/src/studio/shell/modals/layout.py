"""Integer-cell layout geometry for modals, sheets, and drawers.

All geometry is pure and deterministic: no widget performs ad-hoc positioning.
Overlays are positioned by the overlay layer and never escape the terminal
bounds; sub-floor terminals still receive a clamped frame instead of negative
dimensions.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence


def cell_width(text: str) -> int:
    """Display width in terminal cells (wide=2, combining=0)."""

    total = 0
    for char in str(text):
        if not char:
            continue
        if unicodedata.combining(char):
            continue
        if unicodedata.category(char) in ("Mn", "Me", "Cf"):
            continue
        total += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return total


@dataclass(frozen=True)
class OverlayRect:
    """Top-left integer cell rectangle."""

    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "x", int(self.x))
        object.__setattr__(self, "y", int(self.y))
        object.__setattr__(self, "width", max(0, int(self.width)))
        object.__setattr__(self, "height", max(0, int(self.height)))

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def is_empty(self) -> bool:
        return self.width <= 0 or self.height <= 0

    def contains(self, x: int, y: int) -> bool:
        return self.x <= int(x) < self.right and self.y <= int(y) < self.bottom

    def inset(self, dx: int, dy: Optional[int] = None) -> "OverlayRect":
        vertical = dx if dy is None else dy
        width = max(0, self.width - 2 * int(dx))
        height = max(0, self.height - 2 * int(vertical))
        x = min(self.right, self.x + int(dx))
        y = min(self.bottom, self.y + int(vertical))
        return OverlayRect(x, y, width, height)

    def clip(self, bounds: "OverlayRect") -> "OverlayRect":
        x = max(self.x, bounds.x)
        y = max(self.y, bounds.y)
        right = min(self.right, bounds.right)
        bottom = min(self.bottom, bounds.bottom)
        return OverlayRect(x, y, max(0, right - x), max(0, bottom - y))

    def translate(self, dx: int, dy: int) -> "OverlayRect":
        return OverlayRect(self.x + int(dx), self.y + int(dy), self.width, self.height)

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.width, self.height)


def point_in(rect: OverlayRect, x: int, y: int) -> bool:
    return rect.contains(x, y)


def wrap_line_count(text: str, width: int) -> int:
    """Deterministic word-wrap line count (empty text = 0 lines)."""

    if not text:
        return 0
    limit = max(1, int(width))
    lines = 0
    for paragraph in str(text).splitlines() or [""]:
        words = paragraph.split(" ")
        current = ""
        count = 1
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if cell_width(candidate) <= limit:
                current = candidate
                continue
            if current:
                count += 1
                current = ""
            while cell_width(word) > limit:
                # hard-split long words one cell at a time
                take = ""
                for char in word:
                    if cell_width(take + char) > limit:
                        break
                    take += char
                if not take:
                    take = word[0]
                word = word[len(take) :]
                count += 1 if word else 0
            current = word
        lines += count
    return lines


def modal_rect(
    columns: int,
    rows: int,
    *,
    kind: str = "confirm",
    body_lines: int = 0,
    max_width: Optional[int] = None,
) -> OverlayRect:
    """Centered modal frame geometry inside a terminal of ``columns x rows``."""

    cols = max(1, int(columns))
    height_rows = max(1, int(rows))
    if kind in ("help", "notifications", "onboarding", "wizard"):
        default_max = 88
    elif kind in ("sheet", "drawer"):
        default_max = 96
    else:
        default_max = 72
    cap = default_max if max_width is None else max(20, int(max_width))
    width = max(1, min(cap, cols - 4))
    width = min(width, cols)
    max_height = max(1, height_rows - 4)
    desired = max(4, min(max_height, 8 + min(max(0, int(body_lines)), 12)))
    if kind == "help":
        desired = max(10, min(max_height, 18))
    elif kind == "notifications":
        desired = max(8, min(max_height, 16))
    elif kind in ("onboarding", "wizard"):
        desired = max(9, min(max_height, 14))
    elif kind == "confirm":
        desired = max(7, min(max_height, 10 + min(max(0, int(body_lines)), 6)))
    elif kind in ("input", "prompt"):
        desired = max(9, min(max_height, 12 + min(max(0, int(body_lines)), 6)))
    height = max(1, min(desired, max_height, height_rows))
    x = max(0, (cols - width) // 2)
    y = max(0, (height_rows - height) // 2)
    return OverlayRect(x, y, width, height)


@dataclass(frozen=True)
class ModalGeometry:
    """Resolved modal frame, body, footer, input, and button regions."""

    frame: OverlayRect
    body: OverlayRect
    footer: OverlayRect
    input_rect: Optional[OverlayRect] = None
    buttons: Mapping[str, OverlayRect] = field(default_factory=dict)
    close_rect: Optional[OverlayRect] = None

    def button_at(self, x: int, y: int) -> str:
        for value, rect in self.buttons.items():
            if rect.contains(x, y):
                return value
        return ""

    def inside(self, x: int, y: int) -> bool:
        return self.frame.contains(x, y)


def _button_text_width(label: str) -> int:
    return cell_width(f"[ {label} ]")


def modal_layout(
    columns: int,
    rows: int,
    spec: Any,
    *,
    body_lines: Optional[int] = None,
) -> ModalGeometry:
    """Compute frame, body, input, and footer hit regions for *spec*."""

    kind = str(getattr(spec, "kind", "confirm") or "confirm")
    if body_lines is None:
        width_hint = max(20, min(int(getattr(spec, "max_width", 0) or (88 if kind in ("help", "notifications", "onboarding", "wizard") else 72)), max(1, int(columns) - 4)))
        inner = max(8, width_hint - 4)
        body_text = "\n".join(
            part
            for part in (
                str(getattr(spec, "body", "") or ""),
                str(getattr(spec, "consequence", "") or ""),
                str(getattr(spec, "error", "") or ""),
            )
            if part
        )
        body_lines = wrap_line_count(body_text, inner)
    frame = modal_rect(
        columns,
        rows,
        kind=kind,
        body_lines=body_lines,
        max_width=getattr(spec, "max_width", None),
    )
    inner_x = frame.x + 2
    inner_width = max(0, frame.width - 4)
    footer_y = max(frame.y, frame.bottom - 2)
    footer = OverlayRect(inner_x, footer_y, inner_width, 1 if frame.height >= 2 else 0)
    body_top = frame.y + 1
    body_height = max(0, footer_y - body_top)
    body = OverlayRect(inner_x, body_top, inner_width, body_height)

    input_rect: Optional[OverlayRect] = None
    if getattr(spec, "has_input", False):
        label_rows = 1 if getattr(spec, "input_label", "") else 0
        # Body lines precede the input block; keep the field within the body.
        input_y = body.y + min(body.height, int(body_lines or 0) + label_rows)
        available = max(0, body.bottom - input_y)
        if available >= 3:
            input_rect = OverlayRect(inner_x, input_y, inner_width, 3)
        else:
            input_rect = OverlayRect(inner_x, input_y, inner_width, max(0, available))

    buttons: dict[str, OverlayRect] = {}
    cursor_right = frame.right - 2
    for button in reversed(tuple(getattr(spec, "buttons", ()) or ())):
        label = getattr(button, "display_label", None) or getattr(button, "label", getattr(button, "value", ""))
        width = _button_text_width(str(label))
        x = cursor_right - width
        if x < inner_x:
            break
        buttons[str(getattr(button, "value", ""))] = OverlayRect(x, footer_y, width, 1)
        cursor_right = x - 1

    close_rect = None
    if frame.width >= 6 and frame.height >= 2:
        close_rect = OverlayRect(frame.right - 4, frame.y, 3, 1)
    return ModalGeometry(
        frame=frame,
        body=body,
        footer=footer,
        input_rect=input_rect,
        buttons=buttons,
        close_rect=close_rect,
    )


def modal_body_geometry(frame: OverlayRect, *, footer_rows: int = 2) -> OverlayRect:
    top = frame.y + 1
    height = max(0, frame.height - 2 - int(footer_rows))
    return OverlayRect(frame.x + 2, top, max(0, frame.width - 4), height)


def sheet_rect(
    columns: int,
    rows: int,
    side: str,
    size: int,
    *,
    mode: str = "overlay",
    min_size: int = 20,
    max_size: Optional[int] = None,
) -> OverlayRect:
    """Resolve a docked or overlay sheet/drawer rectangle.

    ``side`` is ``left``/``right`` for drawers or ``top``/``bottom`` for
    sheets.  The requested size is clamped to the bounds and terminal size;
    docked and overlay modes share the same geometry so reveals never resize
    the main area underneath an overlay.
    """

    cols = max(1, int(columns))
    height_rows = max(1, int(rows))
    side_key = str(side or "right").strip().lower()
    extent = max(1, int(size))
    if side_key in ("left", "right"):
        upper = cols if max_size is None else max(1, min(cols, int(max_size)))
        lower = min(max(1, int(min_size)), upper)
        width = max(lower, min(upper, extent))
        width = min(width, cols)
        if side_key == "left":
            return OverlayRect(0, 0, width, height_rows)
        return OverlayRect(cols - width, 0, width, height_rows)
    if side_key in ("top", "bottom"):
        upper = height_rows if max_size is None else max(1, min(height_rows, int(max_size)))
        lower = min(max(1, int(min_size)), upper)
        height = max(lower, min(upper, extent))
        height = min(height, height_rows)
        if side_key == "top":
            return OverlayRect(0, 0, cols, height)
        return OverlayRect(0, height_rows - height, cols, height)
    return OverlayRect(0, 0, cols, height_rows)


__all__ = [
    "ModalGeometry",
    "OverlayRect",
    "cell_width",
    "modal_body_geometry",
    "modal_layout",
    "modal_rect",
    "point_in",
    "sheet_rect",
    "wrap_line_count",
]
