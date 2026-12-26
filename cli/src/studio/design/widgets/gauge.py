"""Gauge: bounded meter with needle, scale, thresholds and direct editing.

A gauge reads a scalar between ``min_value`` and ``max_value``, colours it by
semantic threshold zones, and draws a text readout plus bracketed meter.
Interactive gauges respond to Left/Right (or Up/Down), Home/End, PageUp/
PageDown, clicking the track, and dragging over it.  ``warn_at``/``danger_at``
are convenience thresholds; arbitrary :class:`GaugeThreshold` entries are
also supported.  All zones carry textual values and are exposed in ARIA data,
so the meter is never colour-only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget
from .theme import display_width


@dataclass
class GaugeThreshold:
    """A lower-bound zone marker for a gauge."""

    value: float
    token: str = "warning"
    label: str = ""


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, Mapping):
        value = value.get("value", value.get("now", value.get("percent")))
        if value is None:
            return None
    if isinstance(value, bool):
        return float(int(value))
    try:
        number = float(value)
    except Exception:
        return None
    return number if math.isfinite(number) else None


def normalize_thresholds(
    thresholds: Any = None,
    *,
    warn_at: Optional[float] = None,
    danger_at: Optional[float] = None,
) -> List[GaugeThreshold]:
    """Normalise threshold definitions into a sorted list of zones."""
    result: List[GaugeThreshold] = []
    raw = thresholds
    if raw is not None:
        if isinstance(raw, Mapping):
            raw = list(raw.items())
        elif isinstance(raw, (GaugeThreshold, int, float, str)):
            raw = [raw]
        for item in raw or []:
            if isinstance(item, GaugeThreshold):
                result.append(item)
            elif isinstance(item, Mapping):
                number = _to_float(item.get("value", item.get("at", item.get("threshold"))))
                if number is not None:
                    token = str(item.get("token", item.get("tone", item.get("severity", "warning"))) or "warning")
                    result.append(GaugeThreshold(number, token, str(item.get("label", "") or "")))
            elif isinstance(item, (tuple, list)) and item:
                number = _to_float(item[0])
                if number is not None:
                    token = str(item[1]) if len(item) > 1 and item[1] else "warning"
                    label = str(item[2]) if len(item) > 2 and item[2] else ""
                    result.append(GaugeThreshold(number, token, label))
            else:
                number = _to_float(item)
                if number is not None:
                    token = str(getattr(item, "token", getattr(item, "tone", "warning")) or "warning")
                    result.append(GaugeThreshold(number, token, str(getattr(item, "label", "") or "")))
    if warn_at is not None:
        number = _to_float(warn_at)
        if number is not None:
            result.append(GaugeThreshold(number, "warning", "warning"))
    if danger_at is not None:
        number = _to_float(danger_at)
        if number is not None:
            result.append(GaugeThreshold(number, "error", "danger"))
    result.sort(key=lambda threshold: threshold.value)
    return result


def _format_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.3g}"


class Gauge(Widget):
    """Bounded interactive meter widget."""

    widget_name = "Gauge"
    focusable = True

    def __init__(
        self,
        value: Optional[float] = 0.0,
        *,
        min_value: float = 0.0,
        max_value: float = 100.0,
        percent: Optional[float] = None,
        label: str = "",
        unit: str = "%",
        width: Optional[int] = None,
        tone: str = "accent",
        thresholds: Any = None,
        warn_at: Optional[float] = None,
        danger_at: Optional[float] = None,
        show_range: bool = True,
        show_needle: bool = True,
        interactive: bool = True,
        step: Optional[float] = None,
        format_value: Optional[Callable[[float], str]] = None,
        on_change: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_change=on_change, **kwargs)
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.min_value = float(min_value)
        self.max_value = float(max_value)
        if self.max_value <= self.min_value:
            self.max_value = self.min_value + 1.0
        if percent is not None:
            pct = _to_float(percent) or 0.0
            self.value: Optional[float] = self.min_value + max(0.0, min(100.0, pct)) / 100.0 * (self.max_value - self.min_value)
        else:
            self.value = _to_float(value)
        self.unit = str(unit)
        self.width = width
        self.tone = str(tone or "accent")
        self.thresholds = normalize_thresholds(thresholds, warn_at=warn_at, danger_at=danger_at)
        self.show_range = bool(show_range)
        self.show_needle = bool(show_needle)
        self.interactive = bool(interactive)
        if step is not None:
            self.step = max(0.0, float(step))
        else:
            self.step = (self.max_value - self.min_value) / 20.0
        self.format_value = format_value
        self._bar_start_col = 1
        self._bar_width = 0
        self._bar_row = 1
        if self.value is not None:
            self.value = self._clamp(self.value)

    # -- value -------------------------------------------------------------
    def _clamp(self, value: float) -> float:
        return max(self.min_value, min(self.max_value, float(value)))

    @property
    def span(self) -> float:
        return self.max_value - self.min_value

    @property
    def ratio(self) -> float:
        if self.value is None or self.span <= 0:
            return 0.0
        return max(0.0, min(1.0, (self.value - self.min_value) / self.span))

    @property
    def percent_value(self) -> float:
        return self.ratio * 100.0

    def set_bounds(self, min_value: float, max_value: float) -> "Gauge":
        self.min_value = float(min_value)
        self.max_value = float(max_value)
        if self.max_value <= self.min_value:
            self.max_value = self.min_value + 1.0
        if self.value is not None:
            self.value = self._clamp(self.value)
        self.refresh()
        return self

    def set_value(self, value: Optional[float], *, emit: bool = True) -> "Gauge":
        number = _to_float(value)
        self.value = None if number is None else self._clamp(number)
        if emit and self.value is not None:
            self._emit_change(self.value, self.ratio)
        self.refresh()
        return self

    def set_percent(self, percent: float, *, emit: bool = True) -> "Gauge":
        pct = max(0.0, min(100.0, float(percent)))
        return self.set_value(self.min_value + pct / 100.0 * self.span, emit=emit)

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            if "min_value" in value or "min" in value:
                self.min_value = float(value.get("min_value", value.get("min")))
            if "max_value" in value or "max" in value:
                self.max_value = float(value.get("max_value", value.get("max")))
            if self.max_value <= self.min_value:
                self.max_value = self.min_value + 1.0
            if "label" in value:
                self.label = str(value.get("label") or "")
            if "unit" in value:
                self.unit = str(value.get("unit") or "")
            if "percent" in value:
                pct = _to_float(value.get("percent")) or 0.0
                self.value = self._clamp(self.min_value + max(0.0, min(100.0, pct)) / 100.0 * self.span)
            elif "value" in value:
                number = _to_float(value.get("value"))
                self.value = None if number is None else self._clamp(number)
            self.refresh()
            return
        if isinstance(value, (tuple, list)) and value:
            if len(value) >= 3:
                self.min_value = float(value[1])
                self.max_value = float(value[2])
                if self.max_value <= self.min_value:
                    self.max_value = self.min_value + 1.0
            number = _to_float(value[0])
            self.value = None if number is None else self._clamp(number)
        else:
            number = _to_float(value)
            self.value = None if number is None else self._clamp(number)
        self.refresh()

    def zone_for(self, value: Optional[float] = None) -> Tuple[str, str]:
        """Return ``(token, label)`` for the value's active zone."""
        current = self.value if value is None else value
        token = self.tone or "accent"
        zone_label = ""
        if current is None:
            return token, zone_label
        for threshold in self.thresholds:
            if current >= threshold.value:
                token = threshold.token or token
                zone_label = threshold.label or threshold.token
        return token, zone_label

    # -- formatting --------------------------------------------------------
    def _format_value(self, value: float) -> str:
        if self.format_value is not None:
            try:
                body = str(self.format_value(value))
            except Exception:
                body = _format_number(value)
        else:
            body = _format_number(value)
        if self.unit and not body.endswith(self.unit):
            return f"{body}{self.unit}"
        return body

    def _range_label(self, value: float) -> str:
        return f"{_format_number(value)}{self.unit}"

    # -- rendering ---------------------------------------------------------
    def _header_line(self, outer: int, token: str) -> Line:
        line = Line()
        focus_style = self.style("focus", bold=True)
        if self.state == "focus":
            line.add(self.resolver.glyph("focus", ">") + " ", focus_style)
        value_text = self._format_value(self.value if self.value is not None else self.min_value)
        value_text = self.resolver.truncate(value_text, max(1, outer - line.width - 1))
        label_room = max(0, outer - line.width - display_width(value_text) - 1)
        label_style = self.style("text_muted", bold=True)
        if self.state == "disabled":
            label_style = self.style("text_subtle", dim=True)
        if self.label and label_room >= 1:
            line.add(self.resolver.truncate(self.label, label_room), label_style)
        gap = max(1, outer - line.width - display_width(value_text))
        if line.width + gap + display_width(value_text) > outer:
            value_text = self.resolver.truncate(value_text, max(1, outer - line.width))
            gap = max(0, outer - line.width - display_width(value_text))
        line.add(" " * gap)
        value_style = self._fill_style(token)
        if self.state in {"focus", "active"}:
            value_style = self.style(token, bg="selection", bold=True)
        line.add(value_text, value_style)
        return line.truncate(outer)

    def _fill_style(self, token: str) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if state == "focus":
            return self.style(token, bold=True)
        if state == "active":
            return self.style(token, bold=True, reverse=True)
        if state == "hover":
            if token == "accent":
                return self.style("accent_hover", bold=True)
            return self.style(token, bold=True)
        return self.style(token)

    def _render(self, width: int) -> List[Line]:
        outer = min(int(self.width), width) if self.width is not None else width
        outer = max(1, int(outer))
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty" or self.value is None:
            return self.empty_lines(width, self.empty_text if self.value is None or self.state == "empty" else "No value")

        token, _zone_label = self.zone_for()
        if self.state == "disabled":
            token = "text_subtle"
        lines: List[Line] = []
        lines.append(self._header_line(outer, token))

        bar_width = max(1, outer - 2)
        self._bar_start_col = 1
        self._bar_width = bar_width
        self._bar_row = len(lines)
        full_char = self.resolver.glyph("gauge_fill", "#")
        track_char = self.resolver.glyph("gauge_track", "-")
        filled = int(round(self.ratio * bar_width))
        filled = max(0, min(bar_width, filled))
        fill_style = self._fill_style(token)
        track_style = self.style("border_subtle", dim=True) if self.state != "disabled" else self.fill_style("text_subtle")
        bracket_style = self.style("border", bold=self.state in {"focus", "active"})
        if self.state == "disabled":
            bracket_style = self.style("text_subtle", dim=True)
        bar = Line()
        bar.add("[", bracket_style)
        if filled:
            bar.add(full_char * filled, fill_style)
        if bar_width - filled > 0:
            bar.add(track_char * (bar_width - filled), track_style)
        bar.add("]", bracket_style)
        lines.append(bar.truncate(outer))

        if self.show_needle and outer >= 4:
            pointer_col = 1 + int(round(self.ratio * max(0, bar_width - 1)))
            pointer_col = max(0, min(outer - 1, pointer_col))
            pointer = Line(" " * pointer_col)
            pointer_style = self.style("focus", bold=True) if self.state == "focus" else self._fill_style(token)
            pointer.add(self.resolver.glyph("arrow_up", "^"), pointer_style)
            lines.append(pointer)
        if self.show_range and outer >= 12:
            low = self._range_label(self.min_value)
            high = self._range_label(self.max_value)
            if display_width(low) + display_width(high) + 1 <= outer:
                scale = Line()
                scale.add(low, self.style("text_subtle"))
                scale.add(" " * max(1, outer - display_width(low) - display_width(high)))
                scale.add(high, self.style("text_subtle"))
                lines.append(scale.truncate(outer))
        if self.state == "focus":
            # A compact interaction hint on the scale row completes the focus
            # indicator without relying on brightness alone.
            hint = "left/right adjust"
            if outer >= display_width(hint) + 4 and self.interactive:
                hint_line = lines[-1]
                room = max(0, outer - hint_line.width - 2)
                if room >= display_width(hint):
                    hint_line.add("  " + hint, self.style("text_subtle"))
        return lines

    # -- interaction -------------------------------------------------------
    def _adjust(self, delta_steps: float) -> bool:
        if not self.interactive or self.disabled or self.value is None:
            return False
        before = self.value
        self.value = self._clamp(self.value + delta_steps * self.step)
        changed = self.value != before
        if changed:
            self._emit_change(self.value, self.ratio)
        self.refresh()
        return changed

    def _handle_key(self, key: str) -> bool:
        if not self.interactive:
            return super()._handle_key(key)
        if key in {"right", "up", "plus", "+"}:
            return self._adjust(1.0)
        if key in {"left", "down", "minus", "-"}:
            return self._adjust(-1.0)
        if key == "home":
            return self.set_value(self.min_value) is not None
        if key == "end":
            return self.set_value(self.max_value) is not None
        if key == "pagedown":
            return self._adjust(5.0)
        if key == "pageup":
            return self._adjust(-5.0)
        return super()._handle_key(key)

    def _set_from_col(self, col: int) -> bool:
        if not self.interactive or self.disabled or self.value is None or self._bar_width <= 0:
            return False
        offset = max(0, min(self._bar_width - 1, col - self._bar_start_col))
        ratio = offset / max(1, self._bar_width - 1)
        new_value = self._clamp(self.min_value + ratio * self.span)
        changed = new_value != self.value
        self.value = new_value
        if changed:
            self._emit_change(self.value, self.ratio)
        self.refresh()
        return True

    def _handle_click(self, row: int, col: int) -> bool:
        if row != self._bar_row:
            return False
        return self._set_from_col(col)

    def _handle_drag(self, row: int, col: int) -> bool:
        if row != self._bar_row:
            return False
        return self._set_from_col(col)

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        info["role"] = "meter"
        info["valuemin"] = self.min_value
        info["valuemax"] = self.max_value
        if self.value is not None:
            info["valuenow"] = self.value
            info["valuetext"] = self._format_value(self.value)
            token, zone_label = self.zone_for()
            info["zone"] = zone_label or token
        return info

    def describe(self) -> str:
        label = self.label or self.accessible_label
        if self.value is None:
            return f"{label}: {self.state}, no value"
        token, zone_label = self.zone_for()
        zone = f", {zone_label or token} zone" if self.thresholds else ""
        return (
            f"{label}: {self.state}, {self._format_value(self.value)}, "
            f"range {_format_number(self.min_value)} to {_format_number(self.max_value)}{zone}"
        )


GaugeWidget = Gauge

__all__ = ["Gauge", "GaugeThreshold", "GaugeWidget", "normalize_thresholds"]
