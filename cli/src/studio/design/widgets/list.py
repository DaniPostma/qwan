"""List: selectable single/multi list with keyboard, mouse and live items."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, List as TypingList, Mapping, Optional, Sequence, Set, Tuple

from .base import Line, Widget
from .theme import display_width


@dataclass
class ListItem:
    """A single row in :class:`ListWidget`."""

    text: str = ""
    description: str = ""
    id: Optional[str] = None
    disabled: bool = False
    badge: str = ""
    badge_tone: str = "neutral"
    icon: str = ""
    selected: bool = False
    data: Any = None

    @property
    def label(self) -> str:
        return self.text


def coerce_list_item(value: Any) -> ListItem:
    if isinstance(value, ListItem):
        return value
    if isinstance(value, str):
        return ListItem(text=value)
    if isinstance(value, Mapping):
        text = value.get("text", value.get("label", value.get("title", value.get("name", ""))))
        return ListItem(
            text=str(text),
            description=str(value.get("description", value.get("subtitle", value.get("detail", ""))) or ""),
            id=str(value["id"]) if value.get("id") is not None else None,
            disabled=bool(value.get("disabled", False)),
            badge=str(value.get("badge", "") or ""),
            badge_tone=str(value.get("badge_tone", value.get("tone", "neutral"))),
            icon=str(value.get("icon", "") or ""),
            selected=bool(value.get("selected", False)),
            data=value.get("data"),
        )
    if isinstance(value, (tuple, list)) and value:
        text = str(value[0])
        description = str(value[1]) if len(value) > 1 and value[1] is not None else ""
        return ListItem(text=text, description=description)
    text = getattr(value, "text", getattr(value, "label", str(value)))
    return ListItem(
        text=str(text),
        description=str(getattr(value, "description", "") or ""),
        id=getattr(value, "id", None),
        disabled=bool(getattr(value, "disabled", False)),
        badge=str(getattr(value, "badge", "") or ""),
        badge_tone=str(getattr(value, "badge_tone", "neutral")),
        icon=str(getattr(value, "icon", "") or ""),
        selected=bool(getattr(value, "selected", False)),
        data=getattr(value, "data", value),
    )


class ListWidget(Widget):
    """Scrollable selectable list.

    Supports single or multiple selection, disabled rows, badges,
    descriptions, filtering by a caller-provided predicate, keyboard and mouse
    navigation, and live updates through :meth:`set_data`.
    """

    widget_name = "List"
    focusable = True

    def __init__(
        self,
        items: Optional[Iterable[Any]] = None,
        *,
        selected: int = 0,
        multi: bool = False,
        max_rows: Optional[int] = None,
        show_bullets: bool = True,
        filter_text: str = "",
        on_select: Optional[Callable[..., Any]] = None,
        on_activate: Optional[Callable[..., Any]] = None,
        on_toggle: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_submit=on_activate, **kwargs)
        self.items: TypingList[ListItem] = [coerce_list_item(item) for item in (items or [])]
        self.multi = bool(multi)
        self.max_rows = max_rows
        self.show_bullets = bool(show_bullets)
        self.filter_text = str(filter_text)
        self.selected = max(0, int(selected))
        self.checked: Set[int] = {index for index, item in enumerate(self.items) if item.selected}
        self.on_select = on_select
        self.on_activate = on_activate
        self.on_toggle = on_toggle
        self.hover_index: Optional[int] = None
        self.scroll_offset = 0
        self._visible_items: TypingList[Tuple[int, ListItem]] = []

    # -- data API ----------------------------------------------------------
    def set_items(self, items: Iterable[Any]) -> "ListWidget":
        self.items = [coerce_list_item(item) for item in items]
        self.checked = {index for index, item in enumerate(self.items) if item.selected}
        self.selected = min(self.selected, max(0, len(self.items) - 1))
        self._refresh_visible()
        self._clamp_scroll()
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping) and "items" in value:
            value = value["items"]
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple, set)):
            value = list(value) if hasattr(value, "__iter__") else [value]
        self.set_items(value)

    def set_filter(self, text: str) -> "ListWidget":
        self.filter_text = str(text)
        self._refresh_visible()
        self.selected = 0
        self.scroll_offset = 0
        self.refresh()
        return self

    def _matches(self, item: ListItem) -> bool:
        if not self.filter_text:
            return True
        needle = self.filter_text.lower()
        return needle in item.text.lower() or needle in item.description.lower()

    def _refresh_visible(self) -> None:
        self._visible_items = [(index, item) for index, item in enumerate(self.items) if self._matches(item)]
        if not self._visible_items:
            self.selected = 0
        else:
            self.selected = max(0, min(self.selected, len(self._visible_items) - 1))

    def _clamp_scroll(self) -> None:
        if not self._visible_items:
            self._refresh_visible()
        total = len(self._visible_items)
        if self.max_rows is None or self.max_rows <= 0 or total <= self.max_rows:
            self.scroll_offset = 0
            return
        if self.selected < self.scroll_offset:
            self.scroll_offset = self.selected
        elif self.selected >= self.scroll_offset + self.max_rows:
            self.scroll_offset = self.selected - self.max_rows + 1
        self.scroll_offset = max(0, min(self.scroll_offset, total - self.max_rows))

    def _effective_index(self) -> int:
        return max(0, min(self.selected, max(0, len(self._visible_items) - 1)))

    def _active_item(self) -> Optional[ListItem]:
        if not self._visible_items:
            return None
        return self._visible_items[self._effective_index()][1]

    def _move_selection(self, new_index: int, *, emit: bool = True) -> bool:
        if not self._visible_items:
            return False
        new_index = max(0, min(int(new_index), len(self._visible_items) - 1))
        # Skip disabled rows in the direction of travel.
        direction = 1 if new_index >= self.selected else -1
        cursor = new_index
        while 0 <= cursor < len(self._visible_items) and self._visible_items[cursor][1].disabled:
            cursor += direction
        if 0 <= cursor < len(self._visible_items):
            new_index = cursor
        changed = new_index != self.selected
        self.selected = new_index
        self._clamp_scroll()
        if changed and emit:
            _orig_index, item = self._visible_items[self.selected]
            if self.on_select is not None:
                try:
                    self.on_select(item, self.selected)
                except TypeError:
                    try:
                        self.on_select(item)
                    except TypeError:
                        self.on_select()
            self._emit_change(item)
        self.refresh()
        return changed

    def _activate(self) -> bool:
        if not self._visible_items:
            return False
        orig_index, item = self._visible_items[self._effective_index()]
        if item.disabled:
            return False
        if self.multi:
            self.toggle(self.selected)
        activated = False
        if self.on_activate is not None:
            try:
                self.on_activate(item, orig_index)
            except TypeError:
                try:
                    self.on_activate(item)
                except TypeError:
                    self.on_activate()
            activated = True
        self._emit_submit(item, orig_index)
        return activated or self.multi

    def toggle(self, visible_index: Optional[int] = None) -> bool:
        if not self._visible_items:
            return False
        idx = self._effective_index() if visible_index is None else visible_index
        idx = max(0, min(idx, len(self._visible_items) - 1))
        orig_index, item = self._visible_items[idx]
        if item.disabled:
            return False
        if orig_index in self.checked:
            self.checked.discard(orig_index)
        else:
            self.checked.add(orig_index)
        if self.on_toggle is not None:
            try:
                self.on_toggle(item, orig_index in self.checked, orig_index)
            except TypeError:
                try:
                    self.on_toggle(item, orig_index in self.checked)
                except TypeError:
                    self.on_toggle()
        self.refresh()
        return True

    def selected_items(self) -> TypingList[ListItem]:
        if not self.multi:
            item = self._active_item()
            return [item] if item is not None else []
        self._refresh_visible()
        return [item for orig, item in self._visible_items if orig in self.checked]

    # -- rendering ---------------------------------------------------------
    def _badge_style(self, tone: str) -> str:
        mapping = {
            "success": ("success", True), "danger": ("error", True), "error": ("error", True),
            "warning": ("warning", True), "info": ("info", True), "accent": ("accent", True),
        }
        token, bold = mapping.get(tone, ("text_muted", True))
        return self.style(token, bold=bold)

    def _row_style(self, selected: bool, hovered: bool, disabled: bool) -> str:
        if disabled:
            return self.style("text_subtle", dim=True)
        if selected:
            bg = "selection" if self.state == "focus" else "accent_soft"
            return self.style("text", bg=bg, bold=self.state == "focus")
        if hovered:
            return self.style("text", bg="hover")
        return self.style("text")

    def _render_row(self, orig_index: int, item: ListItem, visible_index: int, width: int) -> Line:
        selected = visible_index == self._effective_index()
        hovered = visible_index == self.hover_index
        checked = self.multi and orig_index in self.checked
        style = self._row_style(selected or checked, hovered, item.disabled)
        line = Line()
        marker = self.resolver.glyph("selected", ">") if (selected or checked) else " "
        line.add(f"{marker} ", self.style("accent", bold=True) if (selected or checked) and not item.disabled else style)
        if self.multi:
            check_glyph = self.resolver.glyph("success", "+") if checked else self.resolver.glyph("uncheck", " ")
            if self.resolver.ascii_glyphs and not self.resolver.plain:
                check_glyph = "x" if checked else " "
            line.add(f"[{check_glyph}] ", self.style("success", bold=True) if checked else self.style("text_muted"))
        elif self.show_bullets:
            line.add(f"{self.resolver.glyph('bullet', '-')} ", style)
        if item.icon:
            line.add(item.icon + " ", self.style("text_muted"))
        badge_text = f" [{item.badge}]" if item.badge else ""
        reserved = display_width(badge_text)
        available = max(1, width - line.width - reserved)
        text_part = item.text
        desc_part = ""
        if item.description and available > 4:
            # Reserve space for the muted description after an em dash.
            sep = " — " if not self.resolver.ascii_glyphs else " - "
            room = available - display_width(sep)
            if display_width(text_part) + display_width(sep) < available:
                desc_part = self.resolver.truncate(item.description, max(1, room - display_width(text_part)))
                text_part = self.resolver.truncate(text_part, max(1, available - display_width(desc_part) - display_width(sep)))
                text_part = text_part + sep + desc_part
            else:
                text_part = self.resolver.truncate(item.text, available)
        else:
            text_part = self.resolver.truncate(text_part, available)
        line.add(text_part, style)
        if badge_text and line.width + display_width(badge_text) <= width:
            pad = max(0, width - line.width - display_width(badge_text))
            line.add(" " * pad)
            line.add(badge_text, self._badge_style(item.badge_tone) if not item.disabled else style)
        return line.truncate(width)

    def _render(self, width: int) -> List[Line]:
        self._refresh_visible()
        self._clamp_scroll()
        if self.state in {"loading", "error"}:
            return self.loading_lines(width) if self.state == "loading" else self.error_lines(width)
        if not self._visible_items:
            message = self.empty_text
            if self.items and self.filter_text:
                message = f"No matches for '{self.filter_text}'"
            return self.empty_lines(width, message)
        total = len(self._visible_items)
        if self.max_rows and self.max_rows > 0 and total > self.max_rows:
            start = self.scroll_offset
            end = min(total, start + self.max_rows)
        else:
            start, end = 0, total
        lines: List[Line] = []
        for visible_index in range(start, end):
            orig_index, item = self._visible_items[visible_index]
            lines.append(self._render_row(orig_index, item, visible_index, width))
        if self.max_rows is not None and total > self.max_rows:
            footer = Line()
            footer.add(f"{start + 1}-{end} of {total}", self.style("text_muted"))
            if self.state == "focus":
                footer.add("  " + self.resolver.glyph("arrow_up", "^") + self.resolver.glyph("arrow_down", "v") + " move", self.style("text_subtle"))
            if self.multi:
                footer.add(f"  {len(self.checked)} selected", self.style("text_subtle"))
            lines.append(footer)
        return lines

    # -- interaction -------------------------------------------------------
    def _page_size(self) -> int:
        if self.max_rows and self.max_rows > 0:
            return max(1, int(self.max_rows))
        return max(1, min(10, len(self._visible_items)))

    def _handle_key(self, key: str) -> bool:
        if not self._visible_items:
            return False
        if key in {"down", "j"}:
            return self._move_selection(self.selected + 1)
        if key in {"up", "k"}:
            return self._move_selection(self.selected - 1)
        if key == "home":
            return self._move_selection(0)
        if key == "end":
            return self._move_selection(len(self._visible_items) - 1)
        if key == "pagedown":
            return self._move_selection(self.selected + self._page_size())
        if key == "pageup":
            return self._move_selection(self.selected - self._page_size())
        if key == "enter":
            return self._activate()
        if key == "space":
            if self.multi:
                return self.toggle(self.selected)
            return self._activate()
        return super()._handle_key(key)

    def _handle_click(self, row: int, col: int) -> bool:
        if not self._visible_items:
            return False
        start = self.scroll_offset if (self.max_rows and len(self._visible_items) > self.max_rows) else 0
        visible_index = start + row
        if visible_index < 0 or visible_index >= len(self._visible_items):
            return False
        orig_index, item = self._visible_items[visible_index]
        if item.disabled:
            return False
        self.selected = visible_index
        self._clamp_scroll()
        if self.multi:
            self.toggle(visible_index)
            self._emit_change(item)
        else:
            if self.on_select is not None:
                try:
                    self.on_select(item, orig_index)
                except TypeError:
                    try:
                        self.on_select(item)
                    except TypeError:
                        self.on_select()
            self._activate()
        self.refresh()
        return True

    def _handle_hover(self, row: int, col: int) -> bool:
        if not self._visible_items:
            self.hover_index = None
            return True
        start = self.scroll_offset if (self.max_rows and len(self._visible_items) > self.max_rows) else 0
        visible_index = start + row
        self.hover_index = visible_index if 0 <= visible_index < len(self._visible_items) else None
        return True

    def describe(self) -> str:
        item = self._active_item()
        if item is None:
            return f"{self.accessible_label}: {self.state}, no items"
        idx = self._effective_index()
        extra = ""
        if self.multi:
            extra = f", {len(self.checked)} checked"
        if item.badge:
            extra += f", badge {item.badge}"
        return f"{self.accessible_label}: {self.state}, {item.text}, {idx + 1} of {len(self._visible_items)}{extra}"


List = ListWidget
ListWidgetType = ListWidget

__all__ = ["List", "ListItem", "ListWidget", "coerce_list_item"]
