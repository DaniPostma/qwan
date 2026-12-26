"""Progress: determinate/indeterminate progress bar with reduced motion."""

from __future__ import annotations

from typing import Any, Callable, List, Mapping, Optional, Tuple

from .base import Line, Widget
from .theme import display_width


def _clamp01(value: float) -> float:
    return 0.0 if value <= 0.0 else 1.0 if value >= 1.0 else float(value)


class Progress(Widget):
    """Horizontal progress bar with percentage and optional label.

    Determinate mode renders filled/track cells; indeterminate (or loading)
    mode renders a moving window only while motion is allowed.  Under reduced
    motion the window is static and no timer advancement occurs.  Interactive
    mode supports Left/Right (step), Home/End, and mouse clicks on the track.
    """

    widget_name = "Progress"
    focusable = True

    def __init__(
        self,
        value: float = 0.0,
        *,
        total: float = 1.0,
        percent: Optional[float] = None,
        label: str = "",
        show_percent: bool = True,
        indeterminate: bool = False,
        width: Optional[int] = None,
        interactive: bool = False,
        step: float = 0.05,
        on_change: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_change=on_change, **kwargs)
        self.total = float(total) if total else 1.0
        if percent is not None:
            self.value = _clamp01(float(percent) / 100.0) * self.total
        else:
            self.value = float(value)
        self.label = str(label)
        self.show_percent = bool(show_percent)
        self.indeterminate = bool(indeterminate)
        self.width = width
        self.interactive = bool(interactive)
        self.step = max(0.0, float(step))
        self._phase = 0.0
        self._bar_start_col = 0
        self._bar_width = 0
        self._bar_row = 0
        self._clamp_value()

    # -- value -------------------------------------------------------------
    def _clamp_value(self) -> None:
        self.value = max(0.0, min(self.total, float(self.value)))

    @property
    def ratio(self) -> float:
        if self.total <= 0:
            return 0.0
        return _clamp01(self.value / self.total)

    @property
    def percent_value(self) -> float:
        return self.ratio * 100.0

    def set_value(self, value: float, *, total: Optional[float] = None, emit: bool = True) -> "Progress":
        if total is not None and total:
            self.total = float(total)
        self.value = float(value)
        self._clamp_value()
        self.indeterminate = False
        if emit:
            self._emit_change(self.value, self.ratio)
        self.refresh()
        return self

    def set_percent(self, percent: float, *, emit: bool = True) -> "Progress":
        self.total = 1.0
        self.value = _clamp01(float(percent) / 100.0)
        self.indeterminate = False
        if emit:
            self._emit_change(self.value, self.ratio)
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            if "percent" in value:
                self.set_percent(float(value["percent"]))
            else:
                self.set_value(float(value.get("value", self.value)), total=value.get("total", self.total))
        elif isinstance(value, (tuple, list)) and len(value) == 2:
            self.set_value(float(value[0]), total=float(value[1]))
        elif isinstance(value, (int, float)):
            number = float(value)
            if 0.0 <= number <= 1.0 and self.total == 1.0:
                self.set_value(number)
            elif number > 1.0 and self.total == 100.0:
                self.set_value(number)
            else:
                self.set_value(number)
        self.refresh()

    def set_indeterminate(self, indeterminate: bool = True) -> "Progress":
        self.indeterminate = bool(indeterminate)
        self.refresh()
        return self

    # -- motion ------------------------------------------------------------
    def tick(self, dt_ms: float = 100.0) -> bool:
        if self.resolver.reduced_motion or not (self.indeterminate or self.state == "loading"):
            return False
        if self._bar_width <= 0:
            return False
        self._phase = (self._phase + max(0.0, dt_ms) / 1000.0 * 6.0) % max(1, self._bar_width)
        self.refresh()
        return True

    def _active_indeterminate(self) -> bool:
        return bool(self.indeterminate or self.loading)

    # -- rendering ---------------------------------------------------------
    def _bar_cells(self, bar_width: int) -> Tuple[int, int]:
        filled = int(round(self.ratio * bar_width))
        return max(0, min(bar_width, filled)), bar_width

    def _render_bar(self, bar_width: int, row: int, lines: List[Line]) -> Line:
        resolver = self.resolver
        full_char = resolver.glyph("progress_full", "#")
        track_char = resolver.glyph("progress_track", "-")
        state = self.state
        fill_token = "accent"
        if state == "error":
            fill_token = "error"
        elif state == "loading":
            fill_token = "info"
        elif state == "disabled":
            fill_token = "text_subtle"
        elif state == "active":
            fill_token = "accent_hover"
        line = Line()
        self._bar_start_col = line.width + 1
        self._bar_row = row
        self._bar_width = bar_width
        bar_style = self.style(fill_token, bold=state == "focus")
        track_style = self.style("border_subtle", dim=state == "disabled")
        if state == "disabled":
            bar_style = self.style("text_subtle", dim=True)
        line.add("[", self.style("border"))
        if self._active_indeterminate():
            if resolver.reduced_motion:
                start, length = 0, max(1, bar_width // 4)
            else:
                length = max(1, bar_width // 4)
                start = int(self._phase) % bar_width
            cells = []
            for i in range(bar_width):
                if start <= i < start + length or (start + length > bar_width and i < (start + length) - bar_width):
                    cells.append((full_char, bar_style))
                else:
                    cells.append((track_char, track_style))
            for ch, st in cells:
                line.add(ch, st)
        else:
            filled, _ = self._bar_cells(bar_width)
            use_gradient = (
                resolver.tier == "truecolor"
                and not resolver.reduced_motion
                and not resolver.plain
                and state in {"default", "hover", "focus", "active"}
                and filled > 1
            )
            if use_gradient:
                split = max(1, filled // 2)
                line.add(full_char * split, resolver.style("accent", bold=state == "focus"))
                line.add(full_char * (filled - split), resolver.style("info", bold=state == "focus"))
            elif filled:
                line.add(full_char * filled, bar_style)
            if bar_width - filled > 0:
                line.add(track_char * (bar_width - filled), track_style)
        line.add("]", self.style("border"))
        if self.show_percent:
            pct = f" {int(round(self.percent_value)):d}%"
            line.add(pct, self.style("text", bold=state == "focus"))
        return line

    def _render(self, width: int) -> List[Line]:
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty":
            return self.empty_lines(width)
        outer = min(int(self.width), width) if self.width is not None else width
        outer = max(4, outer)
        lines: List[Line] = []
        # Reserve room for brackets and percent readout.
        pct_reserve = 5 if self.show_percent and outer >= 12 else 0
        bar_width = max(1, outer - 2 - pct_reserve)
        if self.label:
            lines.append(Line(self.resolver.truncate(self.label, outer), self.style("text_muted")))
        bar_row = len(lines)
        lines.append(self._render_bar(bar_width, bar_row, lines))
        if self.state == "loading" and self.loading_text:
            lines.append(Line(self.resolver.truncate(self.loading_text, outer), self.style("info")))
        return lines

    # -- interaction -------------------------------------------------------
    def _adjust(self, delta: float) -> bool:
        if not self.interactive or self.disabled:
            return False
        before = self.value
        self.value = self.value + delta * self.total
        self._clamp_value()
        self.indeterminate = False
        changed = self.value != before
        if changed:
            self._emit_change(self.value, self.ratio)
        self.refresh()
        return changed

    def _handle_key(self, key: str) -> bool:
        if not self.interactive:
            return super()._handle_key(key)
        if key in {"right", "up", "plus", "+"}:
            return self._adjust(self.step)
        if key in {"left", "down", "minus", "-"}:
            return self._adjust(-self.step)
        if key == "home":
            return self.set_value(0.0) is not None
        if key == "end":
            return self.set_value(self.total) is not None
        return super()._handle_key(key)

    def _handle_click(self, row: int, col: int) -> bool:
        if row != self._bar_row or self._bar_width <= 0:
            return False
        if self._active_indeterminate():
            self.set_indeterminate(False)
            return True
        if not self.interactive:
            return False
        relative = max(0, min(self._bar_width, col - self._bar_start_col))
        new_ratio = _clamp01(relative / max(1, self._bar_width))
        before = self.ratio
        self.value = new_ratio * self.total
        self.indeterminate = False
        if self.ratio != before:
            self._emit_change(self.value, self.ratio)
        self.refresh()
        return True

    def aria(self) -> dict:
        data = super().aria()
        if self._active_indeterminate():
            data["valuetext"] = "indeterminate"
        else:
            data["valuemin"] = 0
            data["valuemax"] = 100
            data["valuenow"] = int(round(self.percent_value))
            data["valuetext"] = f"{int(round(self.percent_value))}%"
        return data

    def describe(self) -> str:
        label = self.label or self.accessible_label
        if self._active_indeterminate():
            return f"{label}: {self.state}, indeterminate"
        return f"{label}: {self.state}, {int(round(self.percent_value))}%"


ProgressWidget = Progress

__all__ = ["Progress", "ProgressWidget"]
