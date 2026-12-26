"""LoadingState: responsive busy presentation with spinner and progress.

Displays an animated spinner (frozen to a static glyph under reduced motion),
a title/message, and either a determinate progress bar (``progress`` as 0..1
or ``percent`` as 0..100) or indeterminate activity.  Hosts drive animation by
calling :meth:`tick` with elapsed milliseconds; no wall-clock timers are used.
An optional cancel action participates in the same keyboard/mouse action model
as :mod:`empty_state` and :mod:`error_state`.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from ._state_support import (
    StateAction,
    _focus_highlight,
    build_actions,
    first_enabled,
    invoke_callback,
    normalize_actions,
    render_action_rows,
    wrap_state_text,
)
from .base import Line, Widget
from .theme import display_width


class LoadingState(Widget):
    """Busy/loading panel with spinner, progress bar and optional actions."""

    widget_name = "LoadingState"
    focusable = True

    def __init__(
        self,
        message: Any = "",
        *,
        title: str = "Loading",
        progress: Optional[float] = None,
        percent: Optional[float] = None,
        show_progress: bool = True,
        show_percent: bool = True,
        show_spinner: bool = True,
        frame_ms: float = 100.0,
        actions: Any = None,
        action_label: str = "",
        on_action: Optional[Callable[..., Any]] = None,
        cancel_label: str = "Cancel",
        on_cancel: Optional[Callable[..., Any]] = None,
        show_cancel: Optional[bool] = None,
        secondary_label: str = "",
        on_secondary: Optional[Callable[..., Any]] = None,
        label: str = "",
        width: Optional[int] = None,
        max_width: int = 56,
        compact_below: int = 28,
        align: str = "center",
        selected: int = 0,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("loading", True)
        super().__init__(**kwargs)
        self.title = str(title)
        self.message = str(message if message is not None else "")
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.width = int(width) if width is not None else None
        self.max_width = max(8, int(max_width))
        self.compact_below = max(1, int(compact_below))
        self.align = str(align or "center").lower()
        self.show_progress = bool(show_progress)
        self.show_percent = bool(show_percent)
        self.show_spinner = bool(show_spinner)
        self.frame_ms = max(1.0, float(frame_ms))
        self.frame = 0
        self._phase_ms = 0.0
        self.on_action = on_action
        self.on_cancel = on_cancel
        self.cancel_label = str(cancel_label)
        self.selected = max(0, int(selected))
        self.hover_action: Optional[int] = None
        self._action_spans: Dict[int, List[Tuple[int, int, int]]] = {}

        if percent is not None:
            self.progress: Optional[float] = self._clamp_progress(float(percent) / 100.0)
        elif progress is not None:
            value = float(progress)
            self.progress = self._clamp_progress(value / 100.0 if value > 1.0 else value)
        else:
            self.progress = None

        self.actions: List[StateAction] = build_actions(
            actions,
            action_label=action_label,
            on_action=None,
            secondary_label=secondary_label,
            on_secondary=on_secondary,
        )
        should_cancel = bool(on_cancel is not None) if show_cancel is None else bool(show_cancel)
        if should_cancel and self.cancel_label:
            if all(action.label != self.cancel_label for action in self.actions):
                self.actions.append(
                    StateAction(
                        label=self.cancel_label,
                        value="cancel",
                        tone="default",
                        on_action=on_cancel,
                        data=self.cancel_label,
                    )
                )
        self._clamp_selected()

    # -- data API ----------------------------------------------------------
    @staticmethod
    def _clamp_progress(value: float) -> float:
        try:
            number = float(value)
        except Exception:
            return 0.0
        if number != number:
            return 0.0
        return max(0.0, min(1.0, number))

    def set_progress(self, value: Optional[float], *, percent: bool = False, emit: bool = True) -> Optional[float]:
        self._phase_ms = 0.0
        if value is None:
            self.progress = None
        else:
            number = float(value)
            self.progress = self._clamp_progress(number / 100.0 if percent else number)
        if emit:
            self._emit_change(self.progress)
        self.refresh()
        return self.progress

    def set_percent(self, value: Optional[float], *, emit: bool = True) -> Optional[float]:
        return self.set_progress(value, percent=True, emit=emit)

    def set_progress_done(self) -> "LoadingState":
        self.set_progress(1.0)
        return self

    def set_message(self, message: Any, *, title: Optional[str] = None) -> "LoadingState":
        self.message = str(message if message is not None else "")
        if title is not None:
            self.title = str(title)
        self.refresh()
        return self

    def set_actions(self, actions: Any, *, selected: Optional[int] = None) -> "LoadingState":
        self.actions = normalize_actions(actions)
        if selected is not None:
            self.selected = int(selected)
        self.hover_action = None
        self._clamp_selected()
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            if "title" in value:
                self.title = str(value.get("title") or "")
            if "message" in value or "text" in value or "description" in value:
                self.message = str(value.get("message", value.get("text", value.get("description", ""))) or "")
            if "percent" in value:
                self.set_progress(value.get("percent"), percent=True, emit=False)
            elif "progress" in value:
                self.set_progress(value.get("progress"), emit=False)
            elif value.get("indeterminate") is True:
                self.progress = None
            if "actions" in value:
                self.actions = normalize_actions(value.get("actions"))
                self._clamp_selected()
            elif "cancel_label" in value:
                self.cancel_label = str(value.get("cancel_label") or "")
            if "selected" in value:
                self.selected = max(0, int(value.get("selected") or 0))
                self._clamp_selected()
            self.refresh()
            return
        if isinstance(value, (list, tuple)):
            self.set_actions(value)
            return
        self.set_message(value)

    # -- animation ---------------------------------------------------------
    def tick(self, dt_ms: float = 100.0) -> bool:
        """Advance the spinner frame.  Returns True when a repaint is due."""
        if (
            not self.show_spinner
            or self.disabled
            or self.reduced_motion
            or self.state in {"disabled", "error", "empty"}
        ):
            return False
        try:
            delta = max(0.0, float(dt_ms))
        except Exception:
            return False
        if delta <= 0:
            return False
        frames = self.resolver.spinner_frames()
        if not frames:
            return False
        self._phase_ms += delta
        advance = int(self._phase_ms // self.frame_ms)
        if advance <= 0:
            return False
        self._phase_ms %= self.frame_ms
        old_frame = self.frame
        self.frame = (self.frame + advance) % len(frames)
        if self.frame != old_frame:
            self.refresh()
            return True
        return False

    # -- selection / actions ----------------------------------------------
    def _clamp_selected(self) -> None:
        if not self.actions:
            self.selected = 0
            return
        self.selected = max(0, min(int(self.selected), len(self.actions) - 1))
        if self.actions[self.selected].disabled:
            self.selected = first_enabled(self.actions, self.selected, 1)

    def _move(self, step: int) -> bool:
        if not self.actions:
            return False
        target = first_enabled(self.actions, self.selected + step, step)
        changed = target != self.selected
        self.selected = target
        self.hover_action = None
        if changed:
            self._emit_change(self.actions[target], target)
        self.refresh()
        return True

    def activate_action(self, index: Optional[int] = None) -> bool:
        if not self.actions or self.disabled:
            return False
        target = self.selected if index is None else int(index)
        if target < 0 or target >= len(self.actions):
            return False
        action = self.actions[target]
        if action.disabled:
            return False
        self.selected = target
        is_cancel = action.value == "cancel" or action.label == self.cancel_label
        if action.on_action is not None:
            invoke_callback(action.on_action, action, target, self)
        elif is_cancel and self.on_cancel is not None:
            invoke_callback(self.on_cancel, action, target, self)
        if self.on_action is not None and action.on_action is not self.on_action:
            invoke_callback(self.on_action, action, target, self)
        self._emit_change(action, target)
        self._emit_submit(action, target)
        self.refresh()
        return True

    # -- styling / rendering ----------------------------------------------
    def _spinner_text(self) -> str:
        if self.reduced_motion:
            return self.resolver.glyph("static_spinner", "...")
        frames = self.resolver.spinner_frames()
        if not frames:
            return self.resolver.glyph("static_spinner", "...")
        return frames[self.frame % len(frames)]

    def _spinner_style(self) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if state == "focus":
            return self.style("focus", bg="selection", bold=True)
        if state == "active":
            return self.style("accent", bg="accent_soft", bold=True)
        if state == "hover":
            return self.style("accent_hover", bold=True)
        return self.style("info", bold=True)

    def _title_style(self) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if _focus_highlight(self):
            return self.style("focus", bold=True)
        if state == "active":
            return self.style("accent", bold=True)
        return self.style("text", bold=True)

    def _message_style(self) -> str:
        if self.state == "disabled":
            return self.style("text_subtle", dim=True)
        return self.style("text_muted")

    def _progress_line(self, content_width: int) -> Optional[Line]:
        if not self.show_progress or self.progress is None:
            return None
        percent_text = f" {int(round(self.progress * 100))}%" if self.show_percent else ""
        percent_width = display_width(percent_text)
        bar_width = max(1, content_width - 2 - percent_width)
        filled = int(round(self.progress * bar_width))
        filled = max(0, min(bar_width, filled))
        full_char = self.resolver.glyph("progress_full", "#")
        track_char = self.resolver.glyph("progress_track", "-")
        if self.state == "disabled":
            fill_style = self.style("text_subtle", dim=True)
            track_style = self.style("text_subtle", dim=True)
            bracket_style = self.style("text_subtle", dim=True)
        elif self.state == "focus":
            fill_style = self.style("focus", bold=True)
            track_style = self.style("text_subtle")
            bracket_style = self.style("focus", bold=True)
        else:
            fill_style = self.style("info", bold=True)
            track_style = self.style("border_subtle")
            bracket_style = self.style("text_muted")
        line = Line()
        line.add("[", bracket_style)
        if filled:
            line.add(full_char * filled, fill_style)
        if bar_width - filled:
            line.add(track_char * (bar_width - filled), track_style)
        line.add("]", bracket_style)
        if percent_text:
            line.add(percent_text, self.style("text_muted" if self.state != "disabled" else "text_subtle", dim=self.state == "disabled"))
        return line

    def _render(self, width: int) -> List[Line]:
        outer = min(self.width, width) if self.width is not None else width
        outer = max(1, int(outer))
        self._action_spans = {}
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty":
            return self.empty_lines(width)

        compact = outer < self.compact_below
        centered = self.align == "center" and not compact
        if centered:
            content_width = max(1, min(outer, self.max_width))
            margin = max(0, (outer - content_width) // 2)
        else:
            margin = 1 if outer >= 3 else 0
            content_width = max(1, outer - margin)

        lines: List[Line] = []

        def add_line(line: Line, *, center: bool = True) -> None:
            row = Line(" " * margin)
            if centered and center and line.width < content_width:
                left = (content_width - line.width) // 2
                row.add(" " * left)
            for chunk, style in line.parts:
                row.add(chunk, style)
            lines.append(row.truncate(outer))

        def add_text(text: Any, style: str, *, wrap: bool = False, center: bool = True) -> None:
            if wrap:
                pieces = wrap_state_text(self, text, content_width, style)
            else:
                pieces = [Line(self.resolver.truncate(str(text), content_width), style)]
            for piece in pieces:
                add_line(piece, center=center)

        if self.show_spinner:
            spinner_text = self._spinner_text()
            if self.state == "focus" and spinner_text:
                spinner_line = Line()
                spinner_line.add(spinner_text, self._spinner_style())
                add_line(spinner_line)
            else:
                add_text(spinner_text, self._spinner_style())

        title_text = self.title
        if _focus_highlight(self) and title_text:
            title_text = self.resolver.glyph("focus", ">") + " " + title_text
        if title_text:
            add_text(title_text, self._title_style(), wrap=True)
        if self.message:
            add_text(self.message, self._message_style(), wrap=True)

        progress_line = self._progress_line(content_width)
        if progress_line is not None:
            add_line(progress_line)

        if self.actions:
            action_lines = render_action_rows(
                self,
                self.actions,
                selected=self.selected,
                hovered=self.hover_action,
                content_width=content_width,
                align="center" if centered else "left",
            )
            for line, spans in action_lines:
                row = Line(" " * margin)
                for chunk, style in line.parts:
                    row.add(chunk, style)
                row_index = len(lines)
                lines.append(row.truncate(outer))
                self._action_spans[row_index] = [
                    (index, margin + start, margin + end) for index, start, end in spans
                ]

        if not lines:
            add_text("Loading", self._title_style())
        return lines

    # -- interaction -------------------------------------------------------
    def _action_at(self, row: int, col: int) -> Optional[int]:
        for index, start, end in self._action_spans.get(row, []):
            if start <= col < end:
                return index
        return None

    def _handle_key(self, key: str) -> bool:
        if not self.actions:
            return super()._handle_key(key)
        if key in {"left", "up", "shift+tab", "backtab"}:
            return self._move(-1)
        if key in {"right", "down", "tab"}:
            return self._move(1)
        if key == "home":
            self.selected = first_enabled(self.actions, 0, 1)
            self.refresh()
            return True
        if key == "end":
            self.selected = first_enabled(self.actions, len(self.actions) - 1, -1)
            self.refresh()
            return True
        if key in {"enter", "space"}:
            return self.activate_action(self.selected)
        return super()._handle_key(key)

    def _default_activate(self) -> bool:
        return self.activate_action(self.selected)

    def _handle_click(self, row: int, col: int) -> bool:
        index = self._action_at(row, col)
        if index is None or self.actions[index].disabled:
            return False
        return self.activate_action(index)

    def _handle_hover(self, row: int, col: int) -> bool:
        index = self._action_at(row, col)
        if index != self.hover_action:
            self.hover_action = index
            return True
        return False

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        info["role"] = "progressbar" if self.progress is not None else "status"
        info["busy"] = self.state not in {"disabled", "error", "empty"}
        info["title"] = self.title
        info["message"] = self.message
        info["indeterminate"] = self.progress is None
        info["spinner_frame"] = self.frame
        info["reduced_motion"] = self.reduced_motion
        if self.progress is not None:
            info["valuemin"] = 0.0
            info["valuemax"] = 1.0
            info["valuenow"] = round(self.progress, 4)
            info["valuetext"] = f"{int(round(self.progress * 100))}%"
        info["actions"] = [action.label for action in self.actions]
        if self.actions:
            action = self.actions[self.selected]
            info["selected_index"] = self.selected
            info["selected_action"] = action.label
        return info

    def describe(self) -> str:
        label = self.title or self.label or self.accessible_label
        parts = [f"{label}: {self.state}"]
        if self.progress is not None:
            parts.append(f"{int(round(self.progress * 100))}%")
        else:
            parts.append("indeterminate")
        if self.message:
            text = self.message.replace("\n", " ")
            if len(text) > 80:
                text = text[:77] + "..."
            parts.append(text)
        if self.actions:
            action = self.actions[self.selected]
            parts.append(f"action {self.selected + 1} of {len(self.actions)}: {action.label}")
        if self.reduced_motion:
            parts.append("reduced motion")
        return ", ".join(parts)


LoadingStateWidget = LoadingState

__all__ = ["LoadingState", "LoadingStateWidget"]
