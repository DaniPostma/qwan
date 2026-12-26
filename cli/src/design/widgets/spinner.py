"""Spinner widget with preset/custom frames (Rich renderable + Textual widget)."""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple, Union

from rich.console import Console, ConsoleOptions, Group
from rich.text import Text

from .base import AnimatedWidget
from .theme import glyph, spinner_names, spinner_spec, token, truncate

DEFAULT_SPINNER_PRESET = "braille"


def default_frames(preset: str = DEFAULT_SPINNER_PRESET) -> Tuple[str, ...]:
    """Return the frame tuple for a spinner preset from the theme bridge."""
    frames, _interval = spinner_spec(preset)
    return tuple(frames) or (glyph("running"),)


def spinner_interval(preset: str = DEFAULT_SPINNER_PRESET) -> float:
    """Return the frame interval (seconds) for a spinner preset."""
    return float(spinner_spec(preset)[1])


def normalize_frames(frames: Sequence[str], preset: str = DEFAULT_SPINNER_PRESET) -> Tuple[str, ...]:
    """Normalize frames; empty sequences fall back to the preset frames."""
    normalized = tuple(str(frame) for frame in frames or () if frame is not None)
    return normalized or default_frames(preset)


class Spinner:
    """Pure Rich renderable for a spinner with optional label."""

    def __init__(
        self,
        *,
        frames: Optional[Sequence[str]] = None,
        preset: Optional[str] = None,
        frame_index: int = 0,
        frame: Optional[str] = None,
        label: Optional[str] = None,
        loading: bool = True,
        empty: bool = False,
        empty_text: str = "Nothing to display",
        disabled: bool = False,
        spinning: bool = True,
        label_style: Optional[str] = None,
        spinner_style: Optional[str] = None,
        width: Optional[int] = None,
    ) -> None:
        self.preset = preset or DEFAULT_SPINNER_PRESET
        self.frames = normalize_frames(frames, self.preset) if frames else default_frames(self.preset)
        self.frame_index = int(frame_index)
        self._frame_override = frame
        self.label = label
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.empty_text = empty_text
        self.disabled = bool(disabled)
        self.spinning = bool(spinning)
        self.label_style = label_style
        self.spinner_style = spinner_style
        self.width = width

    @property
    def frame(self) -> str:
        if self._frame_override is not None:
            return str(self._frame_override)
        if not self.frames:
            return glyph("running")
        return self.frames[self.frame_index % len(self.frames)]

    @property
    def interval(self) -> float:
        return spinner_interval(self.preset)

    def lines(self, width: int) -> List[Text]:
        total = max(1, int(self.width or width))
        if self.empty:
            line = Text(self.empty_text, style=token("muted"))
            line.truncate(total, overflow="ellipsis")
            return [line]
        if self.disabled:
            spin_style = f"{token('muted')} dim"
            text_style = f"{token('muted')} dim"
        else:
            spin_style = self.spinner_style or token("primary")
            text_style = self.label_style or token("text")
        line = Text(self.frame, style=spin_style)
        if self.label:
            line.append(f" {self.label}", style=text_style)
        line.truncate(total, overflow="ellipsis")
        return [line]

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.lines(options.max_width))

    def __rich_repr__(self):
        yield "preset", self.preset, DEFAULT_SPINNER_PRESET
        yield "frame_index", self.frame_index, 0
        yield "label", self.label, None


class SpinnerWidget(AnimatedWidget):
    """Animated Textual spinner widget."""

    DEFAULT_CSS = """
    SpinnerWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    SpinnerWidget.-disabled {
        color: $text-disabled;
    }
    """

    def __init__(
        self,
        *,
        preset: str = DEFAULT_SPINNER_PRESET,
        frames: Optional[Sequence[str]] = None,
        interval: Optional[float] = None,
        label: Optional[str] = None,
        spinning: bool = True,
        loading: bool = True,
        empty: bool = False,
        empty_text: str = "Nothing to display",
        label_style: Optional[str] = None,
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        preset_interval = spinner_interval(preset)
        super().__init__(
            loading=loading,
            empty=empty,
            empty_text=empty_text,
            animation_interval=interval if interval is not None else preset_interval,
            name=name,
            id=id,
            classes=classes,
            disabled=disabled,
        )
        self.preset = preset
        self.frames: Tuple[str, ...] = normalize_frames(frames or (), preset)
        self.label = label
        self._spinning = bool(spinning)
        self.label_style = label_style
        self._frame_index = 0

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        return bool(self._spinning) and not bool(self.disabled) and not bool(self.empty)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self.frames))

    # -- API ---------------------------------------------------------------
    @property
    def spinning(self) -> bool:
        return self._spinning

    @spinning.setter
    def spinning(self, spinning: bool) -> None:
        self.set_spinning(spinning)

    def set_spinning(self, spinning: bool = True) -> None:
        self._spinning = bool(spinning)
        self._sync_animation()
        self.refresh()

    def start(self) -> None:
        self.set_spinning(True)

    def stop(self) -> None:
        self.set_spinning(False)

    @property
    def frame(self) -> str:
        return self.frames[self._frame_index % len(self.frames)]

    def set_preset(self, preset: str, *, frames: Optional[Sequence[str]] = None) -> None:
        self.preset = preset
        self.frames = normalize_frames(frames or (), preset)
        self._animation_interval = spinner_interval(preset)
        self._frame_index = 0
        # Restart timer with the new interval.
        self._stop_animation()
        self._sync_animation()
        self.refresh()

    def set_frames(self, frames: Sequence[str], *, interval: Optional[float] = None) -> None:
        self.frames = normalize_frames(frames, self.preset)
        if interval is not None:
            self._animation_interval = max(0.02, float(interval))
            self._stop_animation()
            self._sync_animation()
        self._frame_index = 0
        self.refresh()

    def set_label(self, label: Optional[str]) -> None:
        self.label = label
        self.refresh(layout=True)

    # -- reactive ----------------------------------------------------------
    def watch_loading(self, loading: bool) -> None:
        super().watch_loading(loading)
        self._sync_animation()

    def watch_empty(self, empty: bool) -> None:
        super().watch_empty(empty)
        self._sync_animation()

    def watch_disabled(self, disabled: bool) -> None:
        super().watch_disabled(disabled)
        self._sync_animation()

    def on_mount(self) -> None:
        super().on_mount()
        self._sync_animation()

    def renderable(self) -> Spinner:
        return Spinner(
            frames=self.frames,
            preset=self.preset,
            frame_index=self._frame_index,
            label=self.label,
            loading=bool(self.loading),
            empty=bool(self.empty),
            empty_text=self.empty_text,
            disabled=bool(self.disabled),
            spinning=self.spinning,
            label_style=self.label_style,
        )


def spinner_names_available() -> Tuple[str, ...]:
    """Return spinner preset names from the theme bridge."""
    return tuple(spinner_names())


__all__ = [
    "DEFAULT_SPINNER_PRESET",
    "default_frames",
    "spinner_interval",
    "normalize_frames",
    "Spinner",
    "SpinnerWidget",
    "spinner_names_available",
]
