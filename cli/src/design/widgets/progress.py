"""Progress bars with easing and determinate/indeterminate modes."""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Union

from rich.console import Console, ConsoleOptions, Group
from rich.text import Text

from .base import AnimatedWidget
from .theme import glyph, progress_chars, text_width, token, truncate

EasingFunction = Callable[[float], float]


def ease_linear(t: float) -> float:
    return max(0.0, min(1.0, float(t)))


def ease_in_quad(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return t * t


def ease_out_quad(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) * (1.0 - t)


def ease_in_out_quad(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    if t < 0.5:
        return 2.0 * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 2) / 2.0


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** 3


def ease_out_quint(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** 5


def ease_in_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return t * t * (3.0 - 2.0 * t)


EASINGS: Dict[str, EasingFunction] = {
    "linear": ease_linear,
    "in_quad": ease_in_quad,
    "out_quad": ease_out_quad,
    "in_out_quad": ease_in_out_quad,
    "out_cubic": ease_out_cubic,
    "out_quint": ease_out_quint,
    "in_out_cubic": ease_in_out_cubic,
    "smoothstep": smoothstep,
}


def resolve_easing(easing: Optional[Union[str, EasingFunction]]) -> EasingFunction:
    """Return the easing callable for a name, callable or ``None`` (linear)."""
    if easing is None:
        return ease_linear
    if callable(easing):
        return easing
    key = str(easing).strip().lower().replace("-", "_")
    return EASINGS.get(key, ease_linear)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


class Progress:
    """Pure Rich renderable for a progress bar.

    Determinate mode displays ``value / total``; indeterminate mode (or
    ``loading``) displays a sliding segment driven by ``phase`` (0..1).
    ``style`` selects glyph families: block, line, shade, solid, dense, ascii.
    """

    def __init__(
        self,
        value: float = 0.0,
        total: float = 1.0,
        *,
        ratio: Optional[float] = None,
        label: Optional[str] = None,
        show_percent: bool = True,
        show_values: bool = False,
        percent_decimals: int = 0,
        style: str = "block",
        width: Optional[int] = None,
        indeterminate: bool = False,
        phase: float = 0.0,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "Nothing to display",
        disabled: bool = False,
        easing: Optional[Union[str, EasingFunction]] = None,
        bar_style: Optional[str] = None,
        label_style: Optional[str] = None,
        percent_style: Optional[str] = None,
        focused: bool = False,
    ) -> None:
        self.value = float(value)
        self.total = float(total) if float(total) != 0 else 1.0
        if ratio is not None:
            self.ratio = _clamp01(float(ratio))
        else:
            self.ratio = _clamp01(self.value / self.total)
        self.label = label
        self.show_percent = bool(show_percent)
        self.show_values = bool(show_values)
        self.percent_decimals = max(0, int(percent_decimals))
        self.style = style or "block"
        self.width = width
        self.indeterminate = bool(indeterminate)
        self.phase = float(phase)
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.disabled = bool(disabled)
        self.easing = easing
        self.bar_style = bar_style
        self.label_style = label_style
        self.percent_style = percent_style
        self.focused = bool(focused)

    # -- rendering helpers -------------------------------------------------
    def display_ratio(self) -> float:
        ratio = _clamp01(self.ratio)
        if self.easing is not None:
            fn = resolve_easing(self.easing)
            try:
                ratio = _clamp01(float(fn(ratio)))
            except Exception:
                pass
        return ratio

    def _bar(self, width: int) -> Text:
        width = max(1, int(width))
        full_glyph, partials, empty_glyph = progress_chars(self.style)
        if self.bar_style:
            full_color = self.bar_style
        elif self.disabled:
            full_color = token("muted")
        else:
            full_color = token("primary")
        empty_color = token("muted")

        if self.indeterminate or self.loading:
            segment = max(1, min(width, max(2, width // 4)))
            travel = width + segment
            position = int(_clamp01(self.phase) * travel) - segment
            start = max(0, min(width, position))
            end = max(0, min(width, position + segment))
            before = start
            middle = max(0, end - start)
            after = max(0, width - start - middle)
            bar = Text()
            bar.append(empty_glyph * before, style=empty_color)
            bar.append(full_glyph * middle, style=full_color)
            bar.append(empty_glyph * after, style=empty_color)
            return bar

        ratio = self.display_ratio()
        eighths = ratio * width * 8.0
        # Guard floating point near full width.
        if ratio >= 1.0:
            full_cells = width
            remainder = 0
        else:
            full_cells = int(math.floor(eighths / 8.0))
            remainder = int(math.floor(eighths - full_cells * 8.0))
            if remainder < 0:
                remainder = 0
        full_cells = max(0, min(width, full_cells))
        bar = Text()
        bar.append(full_glyph * full_cells, style=full_color)
        used = full_cells
        if remainder > 0 and partials and used < width:
            index = min(len(partials) - 1, max(0, remainder - 1))
            bar.append(partials[index], style=full_color)
            used += 1
        remaining = max(0, width - used)
        if remaining:
            bar.append(empty_glyph * remaining, style=empty_color)
        return bar

    def lines(self, width: int) -> List[Text]:
        total_width = max(1, int(self.width or width))
        if self.empty:
            line = Text(self.empty_text, style=token("muted"))
            line.truncate(total_width, overflow="ellipsis")
            return [line]

        percent_value = self.display_ratio() * 100.0
        percent_text = ""
        if self.show_percent and not (self.indeterminate or self.loading):
            percent_text = f"{percent_value:.{self.percent_decimals}f}%"
        elif self.show_values and not (self.indeterminate or self.loading):
            percent_text = f"{self.value:g}/{self.total:g}"

        label_text = self.label
        if self.loading and label_text is None:
            label_text = self.loading_text

        pieces_width = 0
        if label_text:
            pieces_width += text_width(str(label_text)) + 1
        if percent_text:
            pieces_width += text_width(percent_text) + 1
        reserved = max(0, total_width - pieces_width)
        bar_width = reserved if self.width is None else max(1, min(reserved, int(self.width)))
        if bar_width < 1:
            bar_width = 1

        line = Text()
        if label_text:
            label_style = self.label_style or (token("muted") if self.disabled else token("text"))
            line.append(str(label_text), style=label_style)
            if reserved > 0:
                line.append(" ")
        line.append_text(self._bar(bar_width))
        if percent_text:
            p_style = self.percent_style or (token("muted") if self.disabled else token("text"))
            line.append(" ")
            line.append(percent_text, style=p_style)
        if self.disabled:
            line.stylize("dim")
        line.truncate(total_width, overflow="ellipsis")
        return [line]

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.lines(options.max_width))

    def __rich_repr__(self):
        yield "value", self.value, 0.0
        yield "total", self.total, 1.0
        yield "indeterminate", self.indeterminate, False
        yield "style", self.style, "block"


class ProgressWidget(AnimatedWidget):
    """Textual progress widget with eased value animation and indeterminate mode."""

    ANIMATION_INTERVAL = 0.04

    DEFAULT_CSS = """
    ProgressWidget {
        width: 100%;
        height: auto;
    }
    ProgressWidget.-disabled {
        color: $text-disabled;
    }
    """

    def __init__(
        self,
        value: float = 0.0,
        total: float = 1.0,
        *,
        label: Optional[str] = None,
        show_percent: bool = True,
        show_values: bool = False,
        percent_decimals: int = 0,
        style: str = "block",
        indeterminate: bool = False,
        easing: Optional[Union[str, EasingFunction]] = "out_cubic",
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "Nothing to display",
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        super().__init__(
            loading=loading,
            empty=empty,
            loading_text=loading_text,
            empty_text=empty_text,
            name=name,
            id=id,
            classes=classes,
            disabled=disabled,
        )
        self.total = float(total) if float(total) != 0 else 1.0
        self._target_ratio = _clamp01(float(value) / self.total)
        self._start_ratio = self._target_ratio
        self._display_ratio = self._target_ratio
        self._animating = False
        self._anim_elapsed = 0.0
        self._anim_duration = 0.0
        self.label = label
        self.show_percent = bool(show_percent)
        self.show_values = bool(show_values)
        self.percent_decimals = max(0, int(percent_decimals))
        self.style = style or "block"
        self.indeterminate = bool(indeterminate)
        self.easing = easing
        self._phase = 0.0

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        return (
            bool(self.loading)
            or bool(self.indeterminate)
            or bool(self._animating)
        )

    def _animation_tick(self) -> None:
        # Slide indeterminate segment: phase loops ~every 1.2 seconds.
        self._phase = (self._phase + (self.ANIMATION_INTERVAL / 1.2)) % 1.0
        if self._animating:
            self._anim_elapsed += self.ANIMATION_INTERVAL
            duration = max(0.0001, self._anim_duration)
            t = _clamp01(self._anim_elapsed / duration)
            fn = resolve_easing(self.easing)
            try:
                eased = _clamp01(float(fn(t)))
            except Exception:
                eased = t
            start = self._start_ratio
            target = self._target_ratio
            self._display_ratio = start + (target - start) * eased
            if t >= 1.0:
                self._display_ratio = target
                self._animating = False
                self._anim_elapsed = 0.0

    # -- API ---------------------------------------------------------------
    @property
    def value(self) -> float:
        return self._display_ratio * self.total

    @value.setter
    def value(self, new_value: float) -> None:
        self.set_progress(new_value, animate=False)

    @property
    def ratio(self) -> float:
        return self._display_ratio

    @ratio.setter
    def ratio(self, new_ratio: float) -> None:
        self._target_ratio = _clamp01(float(new_ratio))
        self._display_ratio = self._target_ratio
        self._animating = False
        self._sync_animation()
        self.refresh()

    def set_progress(
        self,
        value: float,
        *,
        total: Optional[float] = None,
        animate: bool = True,
        duration: float = 0.3,
    ) -> None:
        if total is not None and float(total) != 0:
            self.total = float(total)
        target = _clamp01(float(value) / self.total)
        self._target_ratio = target
        if animate and duration > 0 and abs(target - self._display_ratio) > 1e-6:
            self._start_ratio = self._display_ratio
            self._anim_elapsed = 0.0
            self._anim_duration = max(0.01, float(duration))
            self._animating = True
        else:
            self._start_ratio = target
            self._display_ratio = target
            self._animating = False
        self._sync_animation()
        self.refresh()

    def reset(self, *, total: Optional[float] = None) -> None:
        if total is not None and float(total) != 0:
            self.total = float(total)
        self._target_ratio = 0.0
        self._display_ratio = 0.0
        self._start_ratio = 0.0
        self._animating = False
        self._sync_animation()
        self.refresh()

    def complete(self, *, animate: bool = True, duration: float = 0.3) -> None:
        self.set_progress(self.total, animate=animate, duration=duration)

    def set_indeterminate(self, indeterminate: bool = True) -> None:
        self.indeterminate = bool(indeterminate)
        self._sync_animation()
        self.refresh()

    def watch_loading(self, loading: bool) -> None:
        super().watch_loading(loading)
        self.refresh()

    def watch_empty(self, empty: bool) -> None:
        super().watch_empty(empty)
        self.refresh()

    def renderable(self) -> Progress:
        return Progress(
            value=self._display_ratio * self.total,
            total=self.total,
            ratio=self._display_ratio,
            label=self.label,
            show_percent=self.show_percent,
            show_values=self.show_values,
            percent_decimals=self.percent_decimals,
            style=self.style,
            indeterminate=bool(self.indeterminate),
            phase=self._phase,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            disabled=bool(self.disabled),
            focused=bool(self.has_focus),
        )


__all__ = [
    "EasingFunction",
    "ease_linear",
    "ease_in_quad",
    "ease_out_quad",
    "ease_in_out_quad",
    "ease_out_cubic",
    "ease_out_quint",
    "ease_in_out_cubic",
    "smoothstep",
    "EASINGS",
    "resolve_easing",
    "Progress",
    "ProgressWidget",
]
