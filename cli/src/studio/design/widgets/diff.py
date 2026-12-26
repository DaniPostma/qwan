"""Diff: unified diff parser, builder and selectable diff viewer.

Utilities:

* :func:`parse_unified_diff` turns unified-diff text into :class:`DiffLine`
  records with line numbers for additions, deletions and context.
* :func:`build_unified_diff` / :func:`make_diff` build those records from an
  old and new text using :mod:`difflib`.
* :class:`Diff` renders them with green/red semantic tokens, textual ``+``/
  ``-`` prefixes, optional old/new line-number gutters, change statistics,
  scrolling, keyboard navigation and mouse selection.  Live updates flow
  through :meth:`Diff.set_data`.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget
from .theme import display_width


@dataclass
class DiffLine:
    """One parsed line of a unified diff."""

    kind: str = "context"  # context | add | del | hunk | meta | no_newline
    text: str = ""
    old_no: Optional[int] = None
    new_no: Optional[int] = None

    @property
    def is_change(self) -> bool:
        return self.kind in {"add", "del"}


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.replace("\r\n", "\n").replace("\r", "\n")
    if isinstance(value, (list, tuple)):
        return "\n".join(str(item).rstrip("\r\n") for item in value)
    return str(value)


def parse_unified_diff(diff: Any) -> List[DiffLine]:
    """Parse unified diff text (string or sequence of lines) into records."""
    if diff is None:
        return []
    if isinstance(diff, str):
        raw_lines = diff.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if raw_lines and raw_lines[-1] == "":
            raw_lines.pop()
    elif isinstance(diff, Sequence):
        raw_lines = [str(item).rstrip("\r\n") for item in diff]
    else:
        raw_lines = str(diff).splitlines()

    entries: List[DiffLine] = []
    old_no = 1
    new_no = 1
    in_hunk = False
    index = 0
    total = len(raw_lines)
    while index < total:
        raw = raw_lines[index]
        nxt = raw_lines[index + 1] if index + 1 < total else None

        # File header pairs.
        if raw.startswith("--- ") and nxt is not None and nxt.startswith("+++ "):
            entries.append(DiffLine(kind="meta", text=raw))
            entries.append(DiffLine(kind="meta", text=nxt))
            index += 2
            in_hunk = False
            continue
        if raw.startswith(
            ("diff --git ", "diff --cc ", "index ", "new file mode", "deleted file mode",
             "old mode", "new mode", "similarity index", "rename from", "rename to",
             "Binary files ")
        ):
            entries.append(DiffLine(kind="meta", text=raw))
            index += 1
            continue
        if raw == "":
            index += 1
            continue
        if raw.startswith("@@"):
            match = _HUNK_RE.match(raw)
            if match:
                old_no = int(match.group(1))
                new_no = int(match.group(3))
            entries.append(DiffLine(kind="hunk", text=raw))
            in_hunk = True
            index += 1
            continue
        if raw.startswith("\\"):
            entries.append(DiffLine(kind="no_newline", text=raw[1:].lstrip()))
            index += 1
            continue
        if raw.startswith("+"):
            entry = DiffLine(kind="add", text=raw[1:], new_no=new_no)
            new_no += 1
            entries.append(entry)
            index += 1
            continue
        if raw.startswith("-"):
            entry = DiffLine(kind="del", text=raw[1:], old_no=old_no)
            old_no += 1
            entries.append(entry)
            index += 1
            continue
        if raw.startswith(" "):
            entry = DiffLine(kind="context", text=raw[1:], old_no=old_no, new_no=new_no)
            old_no += 1
            new_no += 1
            entries.append(entry)
            index += 1
            continue
        if not in_hunk:
            # Out-of-hunk prose/meta (or an unpaired file header).
            entries.append(DiffLine(kind="meta", text=raw))
        else:
            # Malformed context line without its leading space: keep readable.
            entry = DiffLine(kind="context", text=raw, old_no=old_no, new_no=new_no)
            old_no += 1
            new_no += 1
            entries.append(entry)
        index += 1
    return entries


def build_unified_diff(
    old: Any,
    new: Any,
    *,
    fromfile: str = "a",
    tofile: str = "b",
    context: int = 3,
) -> List[DiffLine]:
    """Build parsed :class:`DiffLine` entries between two text values."""
    old_lines = _as_text(old).splitlines()
    new_lines = _as_text(new).splitlines()
    raw = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=str(fromfile),
            tofile=str(tofile),
            n=max(0, int(context)),
            lineterm="",
        )
    )
    return parse_unified_diff(raw)


def make_diff(old: Any, new: Any, **kwargs: Any) -> List[DiffLine]:
    """Alias for :func:`build_unified_diff`."""
    return build_unified_diff(old, new, **kwargs)


def _coerce_entries(diff: Any = None, *, old: Any = None, new: Any = None,
                    fromfile: str = "a", tofile: str = "b", context: int = 3) -> List[DiffLine]:
    if diff is None:
        if old is not None or new is not None:
            return build_unified_diff(old, new, fromfile=fromfile, tofile=tofile, context=context)
        return []
    if isinstance(diff, Mapping):
        if "diff" in diff and diff.get("diff") is not None:
            return _coerce_entries(diff.get("diff"))
        if "old" in diff or "new" in diff:
            return build_unified_diff(
                diff.get("old", ""),
                diff.get("new", ""),
                fromfile=str(diff.get("fromfile", fromfile)),
                tofile=str(diff.get("tofile", tofile)),
                context=int(diff.get("context", context)),
            )
        if "lines" in diff:
            return _coerce_entries(diff.get("lines"))
        return []
    if isinstance(diff, DiffLine):
        return [diff]
    if isinstance(diff, str):
        return parse_unified_diff(diff)
    if isinstance(diff, Sequence):
        items = list(diff)
        if all(isinstance(item, DiffLine) for item in items):
            return list(items)
        if len(items) == 2 and all(isinstance(item, str) for item in items):
            first, second = items
            looks_like_diff = any(
                line.startswith(("+", "-", " ", "@@", "\\", "diff ", "index ")) or line == ""
                for text in (first, second)
                for line in text.splitlines()[:1]
            )
            if not looks_like_diff:
                return build_unified_diff(first, second, fromfile=fromfile, tofile=tofile, context=context)
        return parse_unified_diff(items)
    return parse_unified_diff(str(diff))


class Diff(Widget):
    """Selectable unified diff viewer.

    Up/Down (j/k) move line selection, Home/End jump, PageUp/PageDown move a
    screen, ``n``/``p`` jump to the next/previous added/deleted line, and
    Enter/Space activates the selected line.  Hovering highlights a row and
    clicking selects it.  Additions and deletions are marked with ``+``/``-``
    in addition to success/error tokens, and line numbers are dropped below
    36 cells so narrow panes keep readable content.
    """

    widget_name = "Diff"
    focusable = True

    def __init__(
        self,
        diff: Any = None,
        *,
        old: Any = None,
        new: Any = None,
        fromfile: str = "a",
        tofile: str = "b",
        context: int = 3,
        title: str = "",
        width: Optional[int] = None,
        show_header: bool = True,
        show_line_numbers: bool = True,
        show_stats: bool = True,
        max_lines: Optional[int] = None,
        selected: Optional[int] = None,
        on_select: Optional[Callable[..., Any]] = None,
        on_activate: Optional[Callable[..., Any]] = None,
        on_change: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_change=on_change, **kwargs)
        self.title = str(title)
        if self.title and self._accessible_label is None:
            self._accessible_label = self.title
        self.width = width
        self.fromfile = str(fromfile)
        self.tofile = str(tofile)
        self.context = max(0, int(context))
        self.show_header = bool(show_header)
        self.show_line_numbers = bool(show_line_numbers)
        self.show_stats = bool(show_stats)
        self.max_lines = max(1, int(max_lines)) if max_lines is not None else None
        self.on_select = on_select
        self.on_activate = on_activate
        self.entries: List[DiffLine] = _coerce_entries(
            diff, old=old, new=new, fromfile=self.fromfile, tofile=self.tofile, context=self.context
        )
        self.hover_line: Optional[int] = None
        self.scroll_offset = 0
        self.selected = 0
        self._row_start = 0
        self._visible_indexes: List[int] = []
        if selected is None:
            self.selected = self._first_change_index()
        else:
            self.selected = max(0, int(selected))
        self._clamp_selected()
        self._clamp_scroll()

    # -- data API ----------------------------------------------------------
    def _first_change_index(self) -> int:
        for index, entry in enumerate(self.entries):
            if entry.is_change:
                return index
        for index, entry in enumerate(self.entries):
            if entry.kind == "hunk":
                return index
        return 0

    def set_diff(self, diff: Any = None, *, old: Any = None, new: Any = None) -> "Diff":
        self.entries = _coerce_entries(
            diff, old=old, new=new, fromfile=self.fromfile, tofile=self.tofile, context=self.context
        )
        self.selected = self._first_change_index()
        self.hover_line = None
        self.scroll_offset = 0
        self._clamp_selected()
        self._clamp_scroll()
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            self.set_diff(
                value.get("diff", value.get("lines")),
                old=value.get("old"),
                new=value.get("new"),
            )
            return
        if isinstance(value, (tuple, list)) and len(value) == 2 and all(isinstance(item, str) for item in value):
            first, second = value
            looks_like_diff = any(
                line.startswith(("+", "-", " ", "@@", "\\", "diff ", "index "))
                for text in (first, second)
                for line in text.splitlines()[:1]
            )
            if not looks_like_diff:
                self.set_diff(old=first, new=second)
                return
        self.set_diff(value)

    @property
    def stats(self) -> Tuple[int, int]:
        additions = sum(1 for entry in self.entries if entry.kind == "add")
        deletions = sum(1 for entry in self.entries if entry.kind == "del")
        return additions, deletions

    def _clamp_selected(self) -> None:
        if not self.entries:
            self.selected = 0
            self.scroll_offset = 0
            return
        self.selected = max(0, min(int(self.selected), len(self.entries) - 1))

    def _clamp_scroll(self) -> None:
        total = len(self.entries)
        if self.max_lines is None or total <= self.max_lines:
            self.scroll_offset = 0
            return
        if self.selected < self.scroll_offset:
            self.scroll_offset = self.selected
        elif self.selected >= self.scroll_offset + self.max_lines:
            self.scroll_offset = self.selected - self.max_lines + 1
        self.scroll_offset = max(0, min(self.scroll_offset, total - self.max_lines))

    # -- rendering ---------------------------------------------------------
    def _header_lines(self, outer: int) -> List[Line]:
        if not self.show_header:
            return []
        additions, deletions = self.stats
        show_stats = self.show_stats and (additions > 0 or deletions > 0)
        if not self.title and not show_stats:
            return []
        label = self.title if self.title else "Changes"
        add_text = f"+{additions}"
        del_text = f"-{deletions}"
        stats_width = display_width(add_text) + 1 + display_width(del_text) if show_stats else 0
        line = Line()
        reserve = stats_width + (1 if show_stats else 0)
        label_room = max(1, outer - reserve)
        if outer - reserve >= 1:
            line.add(self.resolver.truncate(label, label_room), self.style("text_muted", bold=True))
        if show_stats and line.width + 1 + stats_width <= outer:
            gap = max(1, outer - line.width - stats_width)
            line.add(" " * gap)
            line.add(add_text, self.style("success", bold=True))
            line.add(" ", self.style("text_subtle"))
            line.add(del_text, self.style("error", bold=True))
            lines = [line.truncate(outer)]
        else:
            if not line:
                line.add(self.resolver.truncate(label, outer), self.style("text_muted", bold=True))
            lines = [line.truncate(outer)]
        rule_char = self.resolver.glyph("light_rule", "-")
        lines.append(Line(rule_char * max(0, outer), self.style("border_subtle")))
        return lines

    def _entry_style(self, entry: DiffLine, selected: bool, hovered: bool) -> Tuple[str, bool, bool, bool, Optional[str]]:
        token_map = {
            "add": "success",
            "del": "error",
            "hunk": "info",
            "meta": "text_muted",
            "no_newline": "text_subtle",
            "context": "text",
        }
        token = token_map.get(entry.kind, "text")
        dim = False
        italic = entry.kind == "no_newline"
        bold = entry.kind in {"hunk", "meta"} or selected
        bg: Optional[str] = None
        if self.state == "disabled":
            token = "text_subtle"
            dim = True
            bold = False
            bg = None
        elif selected:
            bg = "selection" if self.state == "focus" else "accent_soft"
            bold = True
            if self.state == "active":
                bg = "selection"
        elif hovered:
            bg = "hover"
        elif self.state == "hover" and entry.is_change:
            bold = True
        return token, bold, dim, italic, bg

    def _render_entry(self, index: int, outer: int, show_numbers: bool, old_width: int, new_width: int) -> Line:
        entry = self.entries[index]
        selected = index == self.selected
        hovered = index == self.hover_line
        token, bold, dim, italic, bg = self._entry_style(entry, selected, hovered)
        text_style = self.style(token, bg=bg, bold=bold, dim=dim, italic=italic)
        marker_bg = bg
        if selected:
            marker = self.resolver.glyph("focus", ">") if self.state == "focus" else self.resolver.glyph("selected", ">")
            marker_token = "focus" if self.state == "focus" else "accent"
            marker_style = self.style(marker_token, bg=marker_bg, bold=True, dim=dim)
        else:
            marker = " "
            marker_style = self.style("text_subtle", bg=marker_bg, dim=dim)

        line = Line()
        line.add(f"{marker} ", marker_style)
        if show_numbers:
            old_text = str(entry.old_no) if entry.old_no is not None else ""
            new_text = str(entry.new_no) if entry.new_no is not None else ""
            old_text = self.resolver.pad(old_text, old_width, align="right")
            new_text = self.resolver.pad(new_text, new_width, align="right")
            number_style = self.style("text_subtle", bg=bg, dim=dim)
            if selected and not dim:
                number_style = self.style("focus" if self.state == "focus" else "accent", bg=bg, bold=True)
            line.add(old_text + " " + new_text + " ", number_style)

        prefix = {"add": "+", "del": "-", "context": " ", "no_newline": "\\"}.get(entry.kind, " ")
        prefix_style = self.style(token, bg=bg, bold=entry.is_change or entry.kind == "no_newline", dim=dim)
        line.add(prefix + " ", prefix_style)
        body = entry.text.replace("\t", "    ")
        line.add(body, text_style)
        ellipsis = self.resolver.glyph("ellipsis", "...")
        return line.truncate(outer, ellipsis=ellipsis)

    def _render(self, width: int) -> List[Line]:
        outer = min(int(self.width), width) if self.width is not None else width
        outer = max(1, int(outer))
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty" or not self.entries:
            return self.empty_lines(width, self.empty_text if self.entries or self.state == "empty" else "No changes")

        self._clamp_selected()
        self._clamp_scroll()
        lines: List[Line] = []
        lines.extend(self._header_lines(outer))
        self._row_start = len(lines)

        total = len(self.entries)
        if self.max_lines is not None and total > self.max_lines:
            start = max(0, min(self.scroll_offset, total - self.max_lines))
            end = start + self.max_lines
            self.scroll_offset = start
        else:
            start, end = 0, total
        visible = list(range(start, end))

        show_numbers = self.show_line_numbers and outer >= 36
        old_width = max((len(str(entry.old_no)) for entry in self.entries if entry.old_no is not None), default=1)
        new_width = max((len(str(entry.new_no)) for entry in self.entries if entry.new_no is not None), default=1)
        self._visible_indexes = []
        for index in visible:
            lines.append(self._render_entry(index, outer, show_numbers, old_width, new_width))
            self._visible_indexes.append(index)

        if self.max_lines is not None and total > self.max_lines:
            footer = Line()
            footer.add(f"{start + 1}-{end} of {total}", self.style("text_muted"))
            if self.state == "focus":
                arrows = self.resolver.glyph("arrow_up", "^") + self.resolver.glyph("arrow_down", "v")
                footer.add(f"  {arrows} move  n/p change", self.style("text_subtle"))
            lines.append(footer)
        return lines

    # -- interaction -------------------------------------------------------
    def _select(self, index: int, *, activate: bool = False) -> bool:
        if not self.entries:
            return False
        target = max(0, min(int(index), len(self.entries) - 1))
        changed = target != self.selected
        self.selected = target
        self._clamp_scroll()
        entry = self.entries[target]
        if changed:
            if self.on_select is not None:
                try:
                    self.on_select(entry, target)
                except TypeError:
                    try:
                        self.on_select(entry)
                    except TypeError:
                        self.on_select(target)
            self._emit_change(entry, target)
        if activate:
            if self.on_activate is not None:
                try:
                    self.on_activate(entry, target)
                except TypeError:
                    try:
                        self.on_activate(entry)
                    except TypeError:
                        self.on_activate(target)
            self._emit_submit(entry, target)
        self.refresh()
        return changed or activate

    def _jump_change(self, step: int) -> bool:
        if not self.entries:
            return False
        index = self.selected + step
        while 0 <= index < len(self.entries):
            if self.entries[index].is_change:
                return self._select(index)
            index += step
        return False

    def _page_size(self) -> int:
        if self.max_lines:
            return max(1, self.max_lines)
        return max(1, min(10, len(self.entries)))

    def _handle_key(self, key: str) -> bool:
        if not self.entries:
            return False
        if key in {"down", "j"}:
            return self._select(self.selected + 1)
        if key in {"up", "k"}:
            return self._select(self.selected - 1)
        if key == "home":
            return self._select(0)
        if key == "end":
            return self._select(len(self.entries) - 1)
        if key == "pagedown":
            return self._select(self.selected + self._page_size())
        if key == "pageup":
            return self._select(self.selected - self._page_size())
        if key in {"enter", "space"}:
            return self._select(self.selected, activate=True)
        if key == "n":
            return self._jump_change(1)
        if key == "p":
            return self._jump_change(-1)
        return super()._handle_key(key)

    def _default_activate(self) -> bool:
        return self._select(self.selected, activate=True)

    def _index_at_row(self, row: int) -> Optional[int]:
        offset = row - self._row_start
        if 0 <= offset < len(self._visible_indexes):
            return self._visible_indexes[offset]
        return None

    def _handle_click(self, row: int, col: int) -> bool:
        index = self._index_at_row(row)
        if index is None:
            return False
        return self._select(index)

    def _handle_hover(self, row: int, col: int) -> bool:
        index = self._index_at_row(row)
        if index != self.hover_line:
            self.hover_line = index
            return True
        return False

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        additions, deletions = self.stats
        info["role"] = "document"
        info["additions"] = additions
        info["deletions"] = deletions
        info["lines"] = len(self.entries)
        if self.entries:
            entry = self.entries[self.selected]
            info["selected_index"] = self.selected
            info["kind"] = entry.kind
            info["valuetext"] = entry.text
        return info

    def describe(self) -> str:
        additions, deletions = self.stats
        label = self.title or self.accessible_label
        if not self.entries:
            return f"{label}: {self.state}, no changes"
        entry = self.entries[self.selected]
        kind_names = {
            "add": "added", "del": "deleted", "context": "context",
            "hunk": "hunk", "meta": "header", "no_newline": "note",
        }
        preview = entry.text.strip()
        if len(preview) > 50:
            preview = preview[:47] + "..."
        return (
            f"{label}: {self.state}, +{additions} -{deletions}, "
            f"{kind_names.get(entry.kind, entry.kind)}: {preview or 'blank'}, "
            f"{self.selected + 1} of {len(self.entries)}"
        )


DiffWidget = Diff

__all__ = [
    "Diff",
    "DiffLine",
    "DiffWidget",
    "build_unified_diff",
    "make_diff",
    "parse_unified_diff",
]
