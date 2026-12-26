"""State and input controller for the notification center overlay.

The center is framework-free: :class:`NotificationCenter` owns selection,
scroll window, filters, loading/error/help flags, and keyboard/mouse handling.
Rendering lives in :mod:`render`; the controller in :mod:`controller` wires the
center to a :class:`ToastQueue` and toasts.
"""

from __future__ import annotations

from typing import Any, Optional

from ..glyphs import ShellGlyphs
from ..models import Rect
from .help import center_help_lines
from .models import Severity, Toast, short_timestamp
from .queue import ActionResult, ToastQueue


SEVERITY_FILTER_ORDER: tuple[Optional[Severity], ...] = (
    None,
    Severity.INFO,
    Severity.SUCCESS,
    Severity.WARNING,
    Severity.ERROR,
)


class NotificationCenter:
    """Filterable, navigable view over a :class:`ToastQueue` history."""

    def __init__(
        self,
        queue: Optional[ToastQueue] = None,
        *,
        page_size: int = 8,
        glyphs: Optional[ShellGlyphs] = None,
    ) -> None:
        self.queue = queue
        self.page_size = max(1, int(page_size))
        self.open = False
        self.selection = 0
        self.scroll = 0
        self.severity: Optional[Severity] = None
        self.unread_only = False
        self.query = ""
        self.editing_query = False
        self.loading = False
        self.loading_message = "Loading notifications..."
        self.error = ""
        self.help_visible = False
        self.status = ""
        self.last_action: Optional[ActionResult] = None
        self.row_hits: list[tuple[Rect, int]] = []
        self.footer_hits: list[tuple[str, Rect]] = []
        self.center_rect: Optional[Rect] = None
        self.glyphs = glyphs or ShellGlyphs()

    @property
    def is_open(self) -> bool:
        return self.open

    @property
    def has_filters(self) -> bool:
        return self.severity is not None or self.unread_only or bool(self.query.strip())

    def _queue(self, queue: Optional[ToastQueue] = None) -> Optional[ToastQueue]:
        if queue is not None:
            self.queue = queue
        return self.queue

    # -- open / close ------------------------------------------------------

    def open_center(self, queue: Optional[ToastQueue] = None) -> bool:
        q = self._queue(queue)
        if self.open:
            return False
        self.open = True
        self.help_visible = False
        self.editing_query = False
        self.selection = 0
        self.scroll = 0
        self.status = ""
        self.row_hits = []
        self.footer_hits = []
        self._clamp(q)
        if q is not None and q.sound is not None:
            q.sound.center_opened()
        return True

    def close_center(self, queue: Optional[ToastQueue] = None) -> bool:
        q = self._queue(queue)
        if not self.open:
            return False
        self.open = False
        self.help_visible = False
        self.editing_query = False
        self.row_hits = []
        self.footer_hits = []
        self.center_rect = None
        if q is not None and q.sound is not None:
            q.sound.center_closed()
        return True

    def toggle(self, queue: Optional[ToastQueue] = None) -> bool:
        if self.open:
            self.close_center(queue)
            return False
        self.open_center(queue)
        return True

    # -- queries -----------------------------------------------------------

    def records(self, queue: Optional[ToastQueue] = None) -> list[Toast]:
        q = self._queue(queue)
        if q is None:
            return []
        return q.filtered_history(
            severity=self.severity,
            unread_only=self.unread_only,
            query=self.query,
        )

    def _clamp(self, queue: Optional[ToastQueue] = None) -> list[Toast]:
        records = self.records(queue)
        total = len(records)
        if total == 0:
            self.selection = 0
            self.scroll = 0
            return records
        self.selection = max(0, min(int(self.selection), total - 1))
        page = max(1, int(self.page_size))
        if self.selection < self.scroll:
            self.scroll = self.selection
        elif self.selection >= self.scroll + page:
            self.scroll = self.selection - page + 1
        max_scroll = max(0, total - page)
        self.scroll = max(0, min(self.scroll, max_scroll))
        if self.scroll > self.selection:
            self.scroll = self.selection
        return records

    def selected(self, queue: Optional[ToastQueue] = None) -> Optional[Toast]:
        records = self._clamp(queue)
        if not records:
            return None
        return records[self.selection]

    def window(
        self,
        rows: Optional[int] = None,
        queue: Optional[ToastQueue] = None,
    ) -> tuple[list[Toast], int, int]:
        """Return visible slice, start offset, and end offset (exclusive)."""

        if rows is not None:
            self.page_size = max(1, int(rows))
        records = self._clamp(queue)
        total = len(records)
        if total == 0:
            return [], 0, 0
        end = min(total, self.scroll + self.page_size)
        return records[self.scroll : end], self.scroll, end

    def summary(self, queue: Optional[ToastQueue] = None):
        q = self._queue(queue)
        if q is None:
            from .models import NotificationSummary

            return NotificationSummary()
        return q.summary()

    # -- selection / filters ----------------------------------------------

    def select(self, index: int, queue: Optional[ToastQueue] = None) -> None:
        self.selection = max(0, int(index))
        self._clamp(queue)

    def move(self, delta: int, queue: Optional[ToastQueue] = None) -> None:
        records = self.records(queue)
        if not records:
            self.selection = 0
            self.scroll = 0
            return
        self.selection = max(0, min(len(records) - 1, self.selection + int(delta)))
        self._clamp(queue)

    def page(self, delta_pages: int, queue: Optional[ToastQueue] = None) -> None:
        self.move(int(delta_pages) * max(1, self.page_size), queue)

    def select_first(self, queue: Optional[ToastQueue] = None) -> None:
        self.selection = 0
        self.scroll = 0
        self._clamp(queue)

    def select_last(self, queue: Optional[ToastQueue] = None) -> None:
        records = self.records(queue)
        self.selection = max(0, len(records) - 1)
        self._clamp(queue)

    def _reset_selection(self) -> None:
        self.selection = 0
        self.scroll = 0

    def set_severity(self, severity: Any) -> Optional[Severity]:
        self.severity = None if severity in (None, "") else Severity.parse(severity)
        self._reset_selection()
        return self.severity

    def cycle_severity(self) -> Optional[Severity]:
        try:
            index = SEVERITY_FILTER_ORDER.index(self.severity)
        except ValueError:
            index = 0
        self.severity = SEVERITY_FILTER_ORDER[(index + 1) % len(SEVERITY_FILTER_ORDER)]
        self._reset_selection()
        return self.severity

    def toggle_unread(self) -> bool:
        self.unread_only = not self.unread_only
        self._reset_selection()
        return self.unread_only

    def set_query(self, query: str) -> str:
        self.query = str(query or "")
        self._reset_selection()
        return self.query

    def clear_filters(self) -> None:
        self.severity = None
        self.unread_only = False
        self.query = ""
        self.editing_query = False
        self._reset_selection()

    def filter_label(self) -> str:
        parts: list[str] = []
        if self.severity is not None:
            parts.append(f"severity={self.severity.value}")
        if self.unread_only:
            parts.append("unread")
        if self.query.strip():
            parts.append(f'query="{self.query.strip()}"')
        return ", ".join(parts) if parts else "all"

    # -- loading / error ---------------------------------------------------

    def begin_loading(self, message: str = "Loading notifications...") -> None:
        self.loading = True
        self.loading_message = str(message or "Loading notifications...")
        self.error = ""
        self.status = self.loading_message

    def finish_loading(self, error: str = "") -> None:
        self.loading = False
        self.error = str(error or "")
        self.status = f"Error: {self.error}" if self.error else "Loaded"

    def set_error(self, message: str) -> None:
        self.loading = False
        self.error = str(message or "Could not load notifications")
        self.status = self.error

    def retry(self, queue: Optional[ToastQueue] = None) -> bool:
        q = self._queue(queue)
        self.loading = False
        if q is not None and q.store is not None:
            restored = q.restore()
            if q.last_error:
                self.error = q.last_error
                self.status = self.error
            else:
                self.error = ""
                self.status = f"Reloaded notifications ({restored} active)"
        else:
            self.error = ""
            self.status = "Notifications refreshed"
        self._clamp(q)
        return True

    # -- keyboard ----------------------------------------------------------

    def _record_action(self, result: ActionResult) -> None:
        self.last_action = result
        if not result.ok:
            payload = result.error or "Action unavailable"
            if result.action is not None and result.action.disabled:
                self.status = f"Disabled: {payload}"
            else:
                self.error = f"Action failed: {payload}"
                self.status = self.error
            return
        self.error = ""
        if result.action is not None:
            self.status = f"{result.action.label}: done"
        elif result.dismissed:
            self.status = "Dismissed"
        else:
            self.status = "Activated"

    def _activate_selected(self, queue: Optional[ToastQueue]) -> bool:
        q = self._queue(queue)
        if q is None:
            return False
        toast = self.selected(q)
        if toast is None:
            return False
        result = q.invoke_action(toast.id)
        self._record_action(result)
        self._clamp(q)
        return True

    def _dismiss_selected(self, queue: Optional[ToastQueue]) -> bool:
        q = self._queue(queue)
        if q is None:
            return False
        toast = self.selected(q)
        if toast is None:
            return False
        if not q.remove_record(toast.id):
            return False
        self.status = "Notification dismissed"
        self.error = ""
        self._clamp(q)
        return True

    def _invoke_shortcut(self, key: str, queue: Optional[ToastQueue]) -> bool:
        q = self._queue(queue)
        if q is None:
            return False
        toast = self.selected(q)
        if toast is None:
            return False
        for action in toast.actions:
            if action.shortcut and action.shortcut == key:
                result = q.invoke_action(toast.id, action.id)
                self._record_action(result)
                self._clamp(q)
                return True
        return False

    def handle_key(self, key: str, queue: Optional[ToastQueue] = None) -> bool:
        """Process one key while open; returns True when the UI changed."""

        q = self._queue(queue)
        if not self.open:
            return False
        raw = str(key or "")
        if raw == "Space":
            raw = " "

        if self.editing_query:
            if raw in ("Esc",):
                self.editing_query = False
                self.status = "Search closed"
                return True
            if raw in ("Enter", "Return"):
                self.editing_query = False
                self._clamp(q)
                self.status = f'Search: "{self.query}"' if self.query else "Search cleared"
                return True
            if raw in ("Backspace", "Backspace2", "Ctrl-H"):
                if self.query:
                    self.query = self.query[:-1]
                    self._reset_selection()
                return True
            if len(raw) == 1 and raw.isprintable():
                self.query += raw
                self._reset_selection()
                return True
            return False

        if self.help_visible:
            if raw in ("?", "Esc", "q", "Q", "Enter", " "):
                self.help_visible = False
                return True
            return False

        if raw in ("Esc", "q"):
            self.close_center(q)
            return True
        if raw == "?":
            self.help_visible = True
            return True
        if raw == "/":
            self.editing_query = True
            self.status = "Search: type to filter, Enter to apply, Esc to close"
            return True
        if raw in ("Up", "k"):
            self.move(-1, q)
            return True
        if raw in ("Down", "j"):
            self.move(1, q)
            return True
        if raw in ("Home", "g"):
            self.select_first(q)
            return True
        if raw in ("End", "G"):
            self.select_last(q)
            return True
        if raw in ("PageUp", "Page_Up", "Prior"):
            self.page(-1, q)
            return True
        if raw in ("PageDown", "Page_Down", "Next"):
            self.page(1, q)
            return True
        if raw == "f":
            severity = self.cycle_severity()
            self._clamp(q)
            self.status = (
                f"Filter: severity={severity.value}" if severity is not None else "Filter: all severities"
            )
            return True
        if raw == "u":
            unread = self.toggle_unread()
            self._clamp(q)
            self.status = "Filter: unread only" if unread else "Filter: unread off"
            return True
        if raw == "x":
            self.clear_filters()
            self._clamp(q)
            self.status = "Filters cleared"
            return True
        if raw == "m":
            if q is not None:
                changed = q.mark_all_read()
                self.status = f"Marked {changed} read"
            return True
        if raw in (" ", "Space"):
            if q is not None:
                toast = self.selected(q)
                if toast is not None:
                    q.mark_read(toast.id)
                    self.status = "Marked read"
            return True
        if raw in ("Enter", "Return", "a"):
            return self._activate_selected(q)
        if raw in ("d", "Delete", "Del"):
            return self._dismiss_selected(q)
        if raw == "c":
            if q is None:
                return False
            count = q.clear()
            self.status = f"Cleared {count} visible toast(s)" if count else "No visible toasts"
            self._clamp(q)
            return True
        if raw in ("C", "Shift-C"):
            if q is None:
                return False
            count = q.clear_history(include_persistent=False)
            self.status = f"Cleared {count} history record(s)"
            self._clamp(q)
            return True
        if raw == "r":
            return self.retry(q)
        if self._invoke_shortcut(raw, q):
            return True
        return False

    # -- mouse -------------------------------------------------------------

    def handle_mouse(self, event: Any, queue: Optional[ToastQueue] = None) -> bool:
        """Handle click/wheel on the rendered center using last hit regions."""

        q = self._queue(queue)
        if not self.open:
            return False
        x = int(getattr(event, "x", -1))
        y = int(getattr(event, "y", -1))
        button = getattr(event, "button", "left")
        clicks = max(1, int(getattr(event, "clicks", 1) or 1))
        scroll = int(getattr(event, "scroll", 0) or getattr(event, "wheel", 0) or 0)

        if self.help_visible:
            self.help_visible = False
            return True
        if scroll:
            delta = scroll if abs(scroll) == 1 else (1 if scroll > 0 else -1)
            self.move(delta, q)
            return True
        if str(button).lower() not in ("left", "1"):
            return False

        for action, rect in list(self.footer_hits):
            if rect.contains(x, y):
                if action == "close":
                    return self.close_center(q)
                if action == "clear":
                    count = q.clear() if q is not None else 0
                    self.status = f"Cleared {count} visible toast(s)" if count else "No visible toasts"
                    self._clamp(q)
                    return True
                if action == "help":
                    self.help_visible = True
                    return True
                if action == "retry":
                    return self.retry(q)
                if action == "filter":
                    self.cycle_severity()
                    self.status = "Filter changed"
                    self._clamp(q)
                    return True
                if action == "search":
                    self.editing_query = True
                    return True

        for rect, toast_id in list(self.row_hits):
            if not rect.contains(x, y):
                continue
            records = self.records(q)
            for index, toast in enumerate(records):
                if toast.id != toast_id:
                    continue
                self.selection = index
                self._clamp(q)
                if q is not None:
                    q.mark_read(toast.id)
                if clicks >= 2:
                    self._activate_selected(q)
                return True
            return True

        if self.center_rect is not None and not self.center_rect.contains(x, y):
            return self.close_center(q)
        return False

    # -- plain fallback ----------------------------------------------------

    def plain_lines(
        self,
        queue: Optional[ToastQueue] = None,
        *,
        include_help: Optional[bool] = None,
        width: int = 72,
    ) -> list[str]:
        q = self._queue(queue)
        glyphs = self.glyphs
        records = self.records(q)
        summary = self.summary(q)
        lines: list[str] = []
        lines.append(
            f"Notifications | total {summary.total} | unread {summary.unread} | "
            f"errors {summary.unresolved_errors} | warnings {summary.warnings}"
        )
        lines.append(f"Filter: {self.filter_label()}")
        if self.loading:
            lines.append(glyphs.glyph("spinner") + " " + self.loading_message)
        if self.error:
            lines.append(f"{glyphs.glyph('error')} error: {self.error} (r retry)")
        if (self.help_visible if include_help is None else include_help):
            for line in center_help_lines(glyphs, width=width):
                lines.append(line)
            return lines
        if not records:
            if self.has_filters:
                lines.append("No notifications match the current filter (x clear)")
            else:
                lines.append("No notifications")
        else:
            page = max(1, int(self.page_size))
            start = min(self.scroll, max(0, len(records) - 1))
            for index in range(start, min(len(records), start + page)):
                toast = records[index]
                marker = glyphs.glyph("active_bar") if index == self.selection else " "
                glyph = glyphs.tone_glyph(toast.tone)
                state = "unread" if not toast.read else "read"
                sticky = " sticky" if toast.sticky and not toast.dismissed else ""
                title = toast.title
                if toast.body:
                    title = f"{title}: {toast.body}"
                if toast.code:
                    title = f"{title} [{toast.code}]"
                lines.append(
                    f"{marker} {glyph} {toast.severity.word.upper()} {state} "
                    f"{short_timestamp(toast.created_at)} {title}{sticky}"
                )
        if self.status:
            lines.append(self.status)
        if q is not None:
            toast = self.selected(q)
            if toast is not None and toast.actions:
                action_bits = []
                for action in toast.actions:
                    suffix = " (disabled)" if action.disabled else ""
                    action_bits.append(f"[{action.shortcut or action.id}] {action.label}{suffix}")
                lines.append("Actions: " + " ".join(action_bits))
        return lines


__all__ = ["NotificationCenter", "SEVERITY_FILTER_ORDER"]
