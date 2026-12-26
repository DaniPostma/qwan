"""Tabs: selectable tab bar with overflow windowing and content panel.

Tabs are normalised into :class:`TabItem` records carrying a label, optional
badge and content.  Long tab strips scroll around the selected tab with
textual overflow arrows; disabled and closable tabs are supported.  The active
tab's content renders below a rule in the same widget, and live data can be
replaced through :meth:`Tabs.set_tabs` / :meth:`Tabs.set_data`.

Keyboard: Left/Right (or h/l) select the previous/next enabled tab, Home/End
jump to the ends, Enter/Space activates the selected tab and ``x``, Delete or
Ctrl+W closes it when closable.  Mouse clicks select tabs, click close glyphs
to close, and click overflow arrows to reveal hidden tabs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget, lines_from_text
from .theme import display_width, wrap_text


@dataclass
class TabItem:
    """One tab header and its associated content."""

    label: str
    content: Any = ""
    id: str = ""
    disabled: bool = False
    closable: bool = False
    badge: str = ""
    data: Any = None

    @property
    def title(self) -> str:
        return self.label


def normalize_tabs(data: Any) -> List[TabItem]:
    """Coerce mappings, pairs, strings and records into :class:`TabItem`s."""
    if data is None:
        return []
    if isinstance(data, TabItem):
        return [data]
    if isinstance(data, Mapping):
        wrapper = None
        for key in ("tabs", "items"):
            if key in data and isinstance(data[key], (list, tuple)):
                wrapper = data[key]
                break
        if wrapper is not None:
            return normalize_tabs(wrapper)
        result: List[TabItem] = []
        for key, value in data.items():
            if isinstance(value, TabItem):
                item = value
                if not item.id:
                    item.id = str(key)
                if item.label in ("", None):
                    item.label = str(key)
                result.append(item)
            elif isinstance(value, Mapping) and any(
                field in value for field in ("content", "body", "label", "disabled", "closable", "badge")
            ):
                result.append(
                    TabItem(
                        label=str(value.get("label", value.get("title", key))),
                        content=value.get("content", value.get("body", "")),
                        id=str(value.get("id", key)),
                        disabled=bool(value.get("disabled", False)),
                        closable=bool(value.get("closable", False)),
                        badge=str(value.get("badge", "") or ""),
                        data=value.get("data", value),
                    )
                )
            else:
                result.append(TabItem(label=str(key), content=value, id=str(key), data=value))
        return result
    if isinstance(data, str):
        return [TabItem(label=data, content="", id=data, data=data)]
    if not isinstance(data, Sequence):
        try:
            data = list(data)
        except Exception:
            return []
    result: List[TabItem] = []
    for index, item in enumerate(data):
        if isinstance(item, TabItem):
            result.append(item)
        elif isinstance(item, Mapping):
            label = item.get("label", item.get("title", item.get("name", f"Tab {index + 1}")))
            result.append(
                TabItem(
                    label=str(label),
                    content=item.get("content", item.get("body", item.get("text", ""))),
                    id=str(item.get("id", item.get("key", f"tab-{index + 1}"))),
                    disabled=bool(item.get("disabled", False)),
                    closable=bool(item.get("closable", False)),
                    badge=str(item.get("badge", "") or ""),
                    data=item.get("data", item),
                )
            )
        elif isinstance(item, (tuple, list)) and item:
            label = str(item[0])
            content = item[1] if len(item) > 1 else ""
            disabled = bool(item[2]) if len(item) > 2 else False
            closable = bool(item[3]) if len(item) > 3 else False
            badge = str(item[4]) if len(item) > 4 and item[4] is not None else ""
            result.append(
                TabItem(
                    label=label,
                    content=content,
                    id=label,
                    disabled=disabled,
                    closable=closable,
                    badge=badge,
                    data=item,
                )
            )
        elif isinstance(item, str):
            result.append(TabItem(label=item, content="", id=item, data=item))
        else:
            label = getattr(item, "label", getattr(item, "title", getattr(item, "name", f"Tab {index + 1}")))
            result.append(
                TabItem(
                    label=str(label),
                    content=getattr(item, "content", getattr(item, "body", "")),
                    id=str(getattr(item, "id", getattr(item, "key", f"tab-{index + 1}"))),
                    disabled=bool(getattr(item, "disabled", False)),
                    closable=bool(getattr(item, "closable", False)),
                    badge=str(getattr(item, "badge", "") or ""),
                    data=getattr(item, "data", item),
                )
            )
    return result


class Tabs(Widget):
    """Tab strip with overflow window, closable tabs and content panel."""

    widget_name = "Tabs"
    focusable = True

    def __init__(
        self,
        tabs: Any = None,
        *,
        items: Any = None,
        label: str = "",
        width: Optional[int] = None,
        selected: int = 0,
        max_tab_width: int = 24,
        closable: bool = False,
        show_content: bool = True,
        show_rule: bool = True,
        max_content_lines: Optional[int] = None,
        empty_tab_text: str = "No content",
        on_select: Optional[Callable[..., Any]] = None,
        on_activate: Optional[Callable[..., Any]] = None,
        on_close: Optional[Callable[..., Any]] = None,
        on_change: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_change=on_change, **kwargs)
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.width = int(width) if width is not None else None
        self.selected = max(0, int(selected))
        self.max_tab_width = max(6, int(max_tab_width))
        self.closable = bool(closable)
        self.show_content = bool(show_content)
        self.show_rule = bool(show_rule)
        self.max_content_lines = max(1, int(max_content_lines)) if max_content_lines is not None else None
        self.empty_tab_text = str(empty_tab_text)
        self.on_select = on_select
        self.on_activate = on_activate
        self.on_close = on_close
        self.hover_index: Optional[int] = None
        self.hover_close_index: Optional[int] = None
        self.tabs: List[TabItem] = normalize_tabs(tabs if tabs is not None else items)
        self._tabs_row = 0
        self._content_row = 0
        self._window_start = 0
        self._window_end = 0
        self._tab_spans: List[Tuple[int, int, int]] = []
        self._close_spans: List[Tuple[int, int, int]] = []
        self._prev_span: Optional[Tuple[int, int, int]] = None
        self._next_span: Optional[Tuple[int, int, int]] = None
        self._clamp_selected()

    # -- data API ----------------------------------------------------------
    def set_tabs(self, tabs: Any, *, selected: Optional[int] = None) -> "Tabs":
        self.tabs = normalize_tabs(tabs)
        if selected is not None:
            self.selected = int(selected)
        self.hover_index = None
        self.hover_close_index = None
        self._clamp_selected()
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            inner = value.get("tabs", value.get("items"))
            if inner is not None:
                chosen = None
                if "selected" in value:
                    chosen = int(value.get("selected") or 0)
                elif "active" in value:
                    chosen = int(value.get("active") or 0)
                self.set_tabs(inner, selected=chosen)
                if "label" in value:
                    self.label = str(value.get("label") or "")
                return
        self.set_tabs(value)

    def add_tab(self, tab: Any, *, select: bool = False) -> TabItem:
        items = normalize_tabs([tab])
        if not items:
            item = TabItem(label=str(tab))
        else:
            item = items[0]
        self.tabs.append(item)
        if select or len(self.tabs) == 1:
            self.selected = len(self.tabs) - 1
            self._clamp_selected()
        self._emit_change(item, len(self.tabs) - 1)
        self.refresh()
        return item

    append = add_tab

    def set_content(self, content: Any, *, index: Optional[int] = None) -> "Tabs":
        if not self.tabs:
            return self
        target = self.selected if index is None else max(0, min(int(index), len(self.tabs) - 1))
        self.tabs[target].content = content
        self.refresh()
        return self

    # -- selection ---------------------------------------------------------
    def _first_enabled(self, start: int, step: int = 1) -> int:
        if not self.tabs:
            return 0
        count = len(self.tabs)
        index = max(0, min(int(start), count - 1))
        if not any(not tab.disabled for tab in self.tabs):
            return index
        for _ in range(count):
            if not self.tabs[index].disabled:
                return index
            index += step
            if index < 0:
                index = count - 1
            elif index >= count:
                index = 0
        return 0

    def _clamp_selected(self) -> None:
        if not self.tabs:
            self.selected = 0
            return
        self.selected = max(0, min(int(self.selected), len(self.tabs) - 1))
        if self.tabs[self.selected].disabled:
            self.selected = self._first_enabled(self.selected, 1)

    @property
    def active_tab(self) -> Optional[TabItem]:
        if not self.tabs:
            return None
        self._clamp_selected()
        return self.tabs[self.selected]

    def select(self, index: int, *, activate: bool = False) -> bool:
        if not self.tabs:
            return False
        target = self._first_enabled(index, 1 if index >= self.selected else -1)
        changed = target != self.selected
        self.selected = target
        self.hover_close_index = None
        tab = self.tabs[target]
        if changed:
            if self.on_select is not None:
                try:
                    self.on_select(tab, target)
                except TypeError:
                    try:
                        self.on_select(tab)
                    except TypeError:
                        self.on_select(target)
            self._emit_change(tab, target)
        if activate:
            if self.on_activate is not None:
                try:
                    self.on_activate(tab, target)
                except TypeError:
                    try:
                        self.on_activate(tab)
                    except TypeError:
                        self.on_activate(target)
            self._emit_submit(tab, target)
        self.refresh()
        return changed or activate

    def activate_selected(self) -> bool:
        if not self.tabs:
            return False
        tab = self.tabs[self.selected]
        if tab.disabled:
            return False
        if self.on_activate is not None:
            try:
                self.on_activate(tab, self.selected)
            except TypeError:
                try:
                    self.on_activate(tab)
                except TypeError:
                    self.on_activate(self.selected)
        self._emit_submit(tab, self.selected)
        self.refresh()
        return True

    def _is_closable(self, tab: TabItem) -> bool:
        return bool(self.closable or tab.closable)

    def close_tab(self, index: Optional[int] = None) -> bool:
        if not self.tabs:
            return False
        target = self.selected if index is None else int(index)
        if target < 0 or target >= len(self.tabs):
            return False
        tab = self.tabs[target]
        if tab.disabled or not self._is_closable(tab):
            return False
        if self.on_close is not None:
            try:
                allowed = self.on_close(tab, target)
            except TypeError:
                try:
                    allowed = self.on_close(tab)
                except TypeError:
                    allowed = self.on_close(target)
            if allowed is False:
                return False
        self.tabs.pop(target)
        if self.selected > target or self.selected >= len(self.tabs):
            self.selected = max(0, self.selected - (1 if self.selected >= target and self.selected > 0 else 0))
        if self.selected >= len(self.tabs):
            self.selected = max(0, len(self.tabs) - 1)
        self.hover_index = None
        self.hover_close_index = None
        self._clamp_selected()
        self._emit_change(self.active_tab, self.selected)
        self.refresh()
        return True

    def close_selected(self) -> bool:
        return self.close_tab(self.selected)

    # -- rendering helpers -------------------------------------------------
    def _segments(self, tab: TabItem, selected: bool) -> List[Tuple[str, str]]:
        closable = self._is_closable(tab)
        badge = tab.badge.strip()
        overhead = 2
        if badge:
            overhead += display_width(f" ({badge})")
        if closable:
            overhead += 2
        label_limit = max(1, self.max_tab_width - overhead)
        label = self.resolver.truncate(tab.label or " ", label_limit)
        segments: List[Tuple[str, str]] = []
        segments.append(("[" if selected else " ", "bracket"))
        segments.append((label, "label"))
        if badge:
            segments.append((f" ({badge})", "badge"))
        if closable:
            segments.append((" ", "space"))
            segments.append((self.resolver.glyph("modal_close", "x"), "close"))
        segments.append(("]" if selected else " ", "bracket"))
        return segments

    def _tab_width(self, tab: TabItem, selected: bool = False) -> int:
        return sum(display_width(text) for text, _role in self._segments(tab, selected))

    def _tab_part_style(self, tab: TabItem, role: str, selected: bool, hovered: bool, close_hovered: bool) -> str:
        state = self.state
        if tab.disabled or state == "disabled":
            return self.style("text_subtle", dim=True)
        if role == "close":
            if close_hovered:
                return self.style("error", bg="error_soft", bold=True)
            if selected:
                return self.style("text_muted", bg="accent_soft" if state != "focus" else "selection")
            return self.style("text_subtle")
        if selected:
            if state == "focus":
                return self.style("focus", bg="selection", bold=True)
            if state == "active":
                return self.style("accent", bg="accent_soft", bold=True, reverse=True)
            if state == "error":
                return self.style("error", bg="error_soft", bold=True)
            if state == "hover":
                return self.style("accent_hover", bg="accent_soft", bold=True)
            return self.style("accent", bg="accent_soft", bold=True)
        if hovered or state == "hover":
            return self.style("text", bg="hover", bold=True)
        if role == "badge":
            return self.style("accent")
        if role in {"bracket", "space"}:
            return self.style("text_subtle")
        return self.style("text_muted")

    def _content_lines(self, content: Any, width: int) -> List[Line]:
        width = max(1, int(width))
        if content is None or content == "":
            return [Line(self.resolver.truncate(f"({self.empty_tab_text})", width), self.style("text_subtle", italic=True))]
        rendered = lines_from_text(content, width=width)
        if not rendered:
            return [Line(self.resolver.truncate(f"({self.empty_tab_text})", width), self.style("text_subtle", italic=True))]
        result: List[Line] = []
        ellipsis = self.resolver.glyph("ellipsis", "...")
        for line in rendered:
            if line.width > width:
                result.extend(line.wrap(width, ellipsis=ellipsis))
            else:
                result.append(line.copy())
        if self.max_content_lines is not None and len(result) > self.max_content_lines:
            result = result[: self.max_content_lines]
            if result:
                result[-1] = result[-1].truncate(width, ellipsis=ellipsis)
        return result

    # -- rendering ---------------------------------------------------------
    def _render(self, width: int) -> List[Line]:
        outer = min(self.width, width) if self.width is not None else width
        outer = max(1, int(outer))
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty" or not self.tabs:
            return self.empty_lines(width, self.empty_text if self.tabs or self.state == "empty" else "No tabs")

        self._clamp_selected()
        self._tab_spans = []
        self._close_spans = []
        self._prev_span = None
        self._next_span = None
        lines: List[Line] = []
        if self.label:
            lines.append(Line(self.resolver.truncate(self.label, outer), self.style("text_muted", bold=True)))
        self._tabs_row = len(lines)

        total = len(self.tabs)
        base_widths = [self._tab_width(tab) for tab in self.tabs]
        total_width = sum(base_widths) + max(0, total - 1)
        start = 0
        end = total
        if total_width > outer:
            avail = max(1, outer - 4)  # reserve two cells for each overflow arrow
            start = self.selected
            end = self.selected + 1
            used = base_widths[self.selected]
            while start > 0 and used + 1 + base_widths[start - 1] <= avail:
                start -= 1
                used += 1 + base_widths[start]
            while end < total and used + 1 + base_widths[end] <= avail:
                used += 1 + base_widths[end]
                end += 1
        self._window_start = start
        self._window_end = end

        header = Line()
        indicator_style = self.style(
            "focus" if self.state == "focus" else "text_muted",
            bg="selection" if self.state == "focus" else None,
            bold=True,
        )
        if start > 0:
            prev_text = self.resolver.glyph("arrow_left", "<") + " "
            span_start = header.width
            header.add(prev_text, indicator_style)
            self._prev_span = (self._tabs_row, span_start, span_start + display_width(prev_text))

        for position, index in enumerate(range(start, end)):
            tab = self.tabs[index]
            if position:
                header.add(" ", self._tab_part_style(tab, "space", False, False, False))
            selected = index == self.selected
            hovered = index == self.hover_index
            segments = self._segments(tab, selected)
            tab_start = header.width
            for text, role in segments:
                if role == "close":
                    close_hovered = self.hover_close_index == index
                    close_start = header.width
                    style = self._tab_part_style(tab, role, selected, hovered, close_hovered)
                    header.add(text, style)
                    close_end = header.width
                    self._close_spans.append((index, close_start, close_end))
                else:
                    style = self._tab_part_style(tab, role, selected, hovered, False)
                    header.add(text, style)
            tab_end = header.width
            self._tab_spans.append((index, tab_start, tab_end))

        if end < total:
            gap = " "
            glyph = self.resolver.glyph("arrow_right", ">")
            header.add(gap, indicator_style)
            span_start = header.width
            header.add(glyph, indicator_style)
            self._next_span = (self._tabs_row, span_start, span_start + display_width(glyph))

        lines.append(header.truncate(outer))

        if self.show_content:
            active = self.tabs[self.selected]
            if self.show_rule:
                rule_char = self.resolver.glyph("light_rule", "-")
                lines.append(Line(rule_char * max(0, outer), self.style("border_subtle")))
            self._content_row = len(lines)
            content_width = max(1, outer - 2)
            for content_line in self._content_lines(active.content, content_width):
                row = Line(" ")
                for chunk, style in content_line.parts:
                    row.add(chunk, self.style("text_subtle", dim=True) if self.state == "disabled" else style)
                lines.append(row.truncate(outer))
        return lines

    # -- interaction -------------------------------------------------------
    def _move(self, step: int) -> bool:
        if not self.tabs:
            return False
        if not any(not tab.disabled for tab in self.tabs):
            return False
        target = self._first_enabled(self.selected + step, 1 if step > 0 else -1)
        if target == self.selected:
            # Wrap around when stepping past an edge; _first_enabled wraps too.
            target = self._first_enabled(
                (self.selected + step) % len(self.tabs), 1 if step > 0 else -1
            )
        return self.select(target)

    def _page_move(self, direction: int) -> bool:
        if not self.tabs:
            return False
        start, end = self._window_start, self._window_end
        if direction < 0:
            if start <= 0:
                return False
            target = self._first_enabled(max(0, start - 1), -1)
            return self.select(target)
        if end >= len(self.tabs):
            return False
        return self.select(self._first_enabled(min(len(self.tabs) - 1, end), 1))

    def _handle_key(self, key: str) -> bool:
        if not self.tabs:
            return False
        if key in {"left", "h"}:
            return self._move(-1)
        if key in {"right", "l"}:
            return self._move(1)
        if key in {"up", "k"}:
            return self._move(-1)
        if key in {"down", "j"}:
            return self._move(1)
        if key == "home":
            return self.select(self._first_enabled(0, 1))
        if key == "end":
            return self.select(self._first_enabled(len(self.tabs) - 1, -1))
        if key == "pageup":
            return self._page_move(-1)
        if key == "pagedown":
            return self._page_move(1)
        if key in {"enter", "space"}:
            return self.activate_selected()
        if key in {"x", "delete", "backspace", "ctrl+w"}:
            return self.close_selected()
        return super()._handle_key(key)

    def _default_activate(self) -> bool:
        return self.activate_selected()

    def _tab_at_col(self, col: int) -> Optional[int]:
        for index, start, end in self._tab_spans:
            if start <= col < end:
                return index
        return None

    def _close_at_col(self, col: int) -> Optional[int]:
        for index, start, end in self._close_spans:
            if start <= col < end:
                return index
        return None

    def _span_contains(self, span: Optional[Tuple[int, int, int]], row: int, col: int) -> bool:
        return bool(span is not None and span[0] == row and span[1] <= col < span[2])

    def _handle_click(self, row: int, col: int) -> bool:
        if row != self._tabs_row or not self.tabs:
            return False
        if self._span_contains(self._prev_span, row, col):
            return self._page_move(-1)
        if self._span_contains(self._next_span, row, col):
            return self._page_move(1)
        close_index = self._close_at_col(col)
        if close_index is not None:
            return self.close_tab(close_index)
        index = self._tab_at_col(col)
        if index is None:
            return False
        tab = self.tabs[index]
        if tab.disabled:
            return False
        if index == self.selected:
            return self.activate_selected()
        return self.select(index)

    def _handle_hover(self, row: int, col: int) -> bool:
        if row != self._tabs_row or not self.tabs:
            changed = self.hover_index is not None or self.hover_close_index is not None
            self.hover_index = None
            self.hover_close_index = None
            return changed
        close_index = self._close_at_col(col)
        tab_index = self._tab_at_col(col)
        changed = close_index != self.hover_close_index or tab_index != self.hover_index
        self.hover_close_index = close_index
        self.hover_index = tab_index
        return changed

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        info["role"] = "tablist"
        info["count"] = len(self.tabs)
        if self.tabs:
            tab = self.tabs[self.selected]
            info["selected_index"] = self.selected
            info["selected"] = tab.label
            info["valuetext"] = tab.label
            info["tab_disabled"] = tab.disabled
            info["closable"] = self._is_closable(tab)
        return info

    def describe(self) -> str:
        label = self.label or self.accessible_label
        if not self.tabs:
            return f"{label}: {self.state}, no tabs"
        tab = self.tabs[self.selected]
        parts = [f"{label}: {self.state}", f"{tab.label} ({self.selected + 1} of {len(self.tabs)})"]
        if tab.badge:
            parts.append(f"badge {tab.badge}")
        if tab.disabled:
            parts.append("disabled")
        if self._is_closable(tab):
            parts.append("closable")
        return ", ".join(parts)


TabsWidget = Tabs

__all__ = ["TabItem", "Tabs", "TabsWidget", "normalize_tabs"]
