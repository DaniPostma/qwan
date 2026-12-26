"""Spinner: stepped activity indicator with reduced-motion static fallback."""

from __future__ import annotations

from typing import Any, Callable, List, Optional, Sequence, Tuple

from .base import Line, Widget


class Spinner(Widget):
    """Animated activity spinner.

    Advances on :meth:`tick` (100 ms per frame by default) when motion is
    enabled.  Under reduced motion the spinner renders a static ``…``/``...``
    glyph and :meth:`tick` is a no-op.  Spinner is focusable and toggles
    activity on Enter/Space/click, which lets a user pause a busy indicator.
    """

    widget_name = "Spinner"
    focusable = True

    def __init__(
        self,
        label: str = "",
        *,
        frames: Optional[Sequence[str]] = None,
        interval_ms: int = 100,
        active: bool = True,
        width: Optional[int] = None,
        on_toggle: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.label = str(label)
        self._custom_frames = tuple(str(frame) for frame in frames) if frames else None
        self.interval_ms = max(10, int(interval_ms))
        self.active = bool(active)
        self.width = width
        self.on_toggle = on_toggle
        self.frame_index = 0
        self._accumulator = 0.0
        self._step_ms = self.interval_ms

    # -- frames ------------------------------------------------------------
    def frames(self) -> Tuple[str, ...]:
        if self._custom_frames:
            return self._custom_frames
        return self.resolver.spinner_frames()

    def current_frame(self) -> str:
        if self.resolver.reduced_motion:
            return self.resolver.glyph("static_spinner", "...")
        frames = self.frames()
        if not frames:
            return self.resolver.glyph("static_spinner", "...")
        return frames[self.frame_index % len(frames)]

    def set_frames(self, frames: Optional[Sequence[str]]) -> "Spinner":
        self._custom_frames = tuple(str(frame) for frame in frames) if frames else None
        self.frame_index = 0
        self.refresh()
        return self

    # -- animation ---------------------------------------------------------
    def tick(self, dt_ms: float = 100.0) -> bool:
        if self.resolver.reduced_motion or not self.active:
            return False
        if self.disabled:
            return False
        self._accumulator += max(0.0, float(dt_ms))
        advanced = False
        while self._accumulator >= self.interval_ms:
            self._accumulator -= self.interval_ms
            self.frame_index = (self.frame_index + 1) % max(1, len(self.frames()))
            advanced = True
        if advanced:
            self.refresh()
        return advanced

    def toggle_active(self, active: Optional[bool] = None) -> "Spinner":
        self.active = (not self.active) if active is None else bool(active)
        if self.on_toggle is not None:
            try:
                self.on_toggle(self.active)
            except TypeError:
                self.on_toggle()
        self.refresh()
        return self

    # -- rendering ---------------------------------------------------------
    def _token(self) -> str:
        state = self.state
        if state == "error":
            return "error"
        if state == "loading":
            return "info"
        if state == "active":
            return "accent"
        if state == "disabled":
            return "text_subtle"
        if state == "hover":
            return "accent_hover"
        return "accent"

    def _render(self, width: int) -> List[Line]:
        outer = min(int(self.width), width) if self.width is not None else width
        outer = max(1, outer)
        if self.state == "error":
            return self.error_lines(outer)
        if self.state == "empty":
            return self.empty_lines(outer)
        frame = self.current_frame()
        token = self._token()
        style = self.style(token, bold=self.state in {"focus", "loading", "active"})
        if self.state == "disabled":
            style = self.style("text_subtle", dim=True)
        line = Line()
        if self.state == "focus":
            line.add(self.resolver.glyph("focus", ">") + " ", self.style("focus"))
        line.add(frame, style)
        if self.active or self.resolver.reduced_motion:
            label = self.label or self.loading_text
        else:
            label = self.label
        if label:
            room = max(1, outer - line.width - 1)
            line.add(" ", "")
            line.add(self.resolver.truncate(label, room), self.style("text") if self.state != "disabled" else self.style("text_subtle", dim=True))
        if not self.active and not label:
            line.add(" paused", self.style("text_muted"))
        return [line]

    # -- interaction -------------------------------------------------------
    def _handle_key(self, key: str) -> bool:
        if key in {"enter", "space"}:
            self.toggle_active()
            return True
        return super()._handle_key(key)

    def _handle_click(self, row: int, col: int) -> bool:
        self.toggle_active()
        return True

    def describe(self) -> str:
        state = "paused" if not self.active else self.state
        if self.resolver.reduced_motion:
            state += ", reduced motion static"
        label = self.label or self.accessible_label
        return f"{label}: {state}" if label else f"Spinner: {state}"


SpinnerWidget = Spinner

__all__ = ["Spinner", "SpinnerWidget"]
