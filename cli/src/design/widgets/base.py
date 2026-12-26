"""Shared Textual widget bases and Rich state helpers for design.widgets."""

from __future__ import annotations

from typing import Any, Optional

from rich.console import Console, ConsoleOptions, RenderableType
from rich.text import Text
from textual import events
from textual.reactive import reactive
from textual.widget import Widget

from .theme import glyph, token, truncate

DEFAULT_LOADING_TEXT = "Loading…"
DEFAULT_EMPTY_TEXT = "Nothing to display"


def state_lines(
    *,
    loading: bool = False,
    empty: bool = False,
    loading_text: str = DEFAULT_LOADING_TEXT,
    empty_text: str = DEFAULT_EMPTY_TEXT,
    loading_frame: Optional[str] = None,
    disabled: bool = False,
    width: Optional[int] = None,
) -> list[Text]:
    """Build Rich ``Text`` lines describing loading/empty state.

    Returns an empty list when the widget has normal content.  A loading state
    takes precedence over empty.  ``width`` optionally truncates the message.
    """
    if loading:
        frame = loading_frame if loading_frame is not None else glyph("running")
        message = f"{frame} {loading_text}".strip()
        style = token("muted") if disabled else token("primary")
        text = Text(message, style=style)
    elif empty:
        text = Text(empty_text, style=token("muted"))
    else:
        return []
    if width is not None and width > 0:
        text.truncate(max(1, width), overflow="ellipsis")
    return [text]


def state_text(*, width: Optional[int] = None, **kwargs: Any) -> Optional[Text]:
    """Return a single Rich ``Text`` line for the current state, or ``None``."""
    lines = state_lines(width=width, **kwargs)
    return lines[0] if lines else None


def dim_if_disabled(style: str, disabled: bool) -> str:
    """Append ``dim`` to a Rich style string when disabled."""
    if not disabled:
        return style
    return f"{style} dim".strip()


def surface_style(disabled: bool = False) -> str:
    """Default text-on-surface Rich style derived from tokens."""
    base = f"{token('text')} on {token('surface')}"
    return dim_if_disabled(base, disabled)


class RichWidget(Widget):
    """Base for widgets that draw a single Rich renderable.

    Handles reusable ``loading`` / ``empty`` reactive state plus refresh on
    ``disabled`` changes.  Widgets should override :meth:`renderable`.
    Focus is opt-in on subclasses via the ``can_focus`` class attribute.
    """

    DEFAULT_CSS = """
    RichWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    RichWidget.-state-loading {
        color: $text-muted;
    }
    RichWidget.-state-empty {
        color: $text-muted;
    }
    RichWidget.-state-disabled {
        color: $text-disabled;
    }
    """

    loading: reactive[bool] = reactive(False)
    empty: reactive[bool] = reactive(False)

    def __init__(
        self,
        *,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = DEFAULT_LOADING_TEXT,
        empty_text: str = DEFAULT_EMPTY_TEXT,
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        super().__init__(name=name, id=id, classes=classes, disabled=disabled)
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.set_reactive(RichWidget.loading, bool(loading))
        self.set_reactive(RichWidget.empty, bool(empty))

    # -- state API ---------------------------------------------------------
    @property
    def is_busy(self) -> bool:
        """True while loading."""
        return bool(self.loading)

    def set_loading(self, loading: bool = True, text: Optional[str] = None) -> None:
        """Toggle loading state, optionally replacing the loading label."""
        if text is not None:
            self.loading_text = text
        self.loading = bool(loading)

    def set_empty(self, empty: bool = True, text: Optional[str] = None) -> None:
        """Toggle empty state, optionally replacing the empty label."""
        if text is not None:
            self.empty_text = text
        self.empty = bool(empty)

    def clear_states(self) -> None:
        """Clear both loading and empty state flags."""
        self.loading = False
        self.empty = False

    def render_state(
        self,
        *,
        width: Optional[int] = None,
        loading_frame: Optional[str] = None,
    ) -> Optional[Text]:
        """Return the current loading/empty Rich line (or ``None``)."""
        return state_text(
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=loading_frame,
            disabled=bool(self.disabled),
            width=width,
        )

    # -- rendering ---------------------------------------------------------
    def renderable(self) -> RenderableType:
        """Return the Rich renderable describing this widget."""
        return Text("")

    def render(self) -> RenderableType:
        return self.renderable()

    # -- reactive updates --------------------------------------------------
    def watch_loading(self, loading: bool) -> None:
        self.refresh(layout=True)

    def watch_empty(self, empty: bool) -> None:
        self.refresh(layout=True)

    def watch_disabled(self, disabled: bool) -> None:
        try:
            super().watch_disabled(disabled)  # type: ignore[misc]
        except Exception:
            pass
        self.refresh(layout=True)

    def watch_has_focus(self, has_focus: bool) -> None:
        try:
            super().watch_has_focus(has_focus)  # type: ignore[misc]
        except Exception:
            pass
        self.refresh()


class AnimatedWidget(RichWidget):
    """``RichWidget`` with a managed interval timer for frame animation.

    Subclasses override :meth:`_should_animate` and :meth:`_animation_tick`.
    Timers start on mount and when loading/animation flags toggle; they are
    always stopped when the widget unmounts.
    """

    ANIMATION_INTERVAL: float = 0.09

    def __init__(self, *args: Any, animation_interval: Optional[float] = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._animation_interval = float(
            animation_interval if animation_interval is not None else self.ANIMATION_INTERVAL
        )
        self._anim_timer: Any = None
        self._animation_tick_count = 0

    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        """Advance one animation frame (subclasses override)."""
        self._animation_tick_count += 1

    def _on_animation_timer(self) -> None:
        if not self._should_animate():
            self._sync_animation()
            return
        self._animation_tick()
        self.refresh()

    def _sync_animation(self) -> None:
        if not getattr(self, "is_mounted", False):
            return
        if self._should_animate():
            if self._anim_timer is None:
                self._anim_timer = self.set_interval(
                    max(0.02, self._animation_interval), self._on_animation_timer
                )
        elif self._anim_timer is not None:
            try:
                self._anim_timer.stop()
            except Exception:
                pass
            self._anim_timer = None

    def _stop_animation(self) -> None:
        if self._anim_timer is not None:
            try:
                self._anim_timer.stop()
            except Exception:
                pass
            self._anim_timer = None

    def on_mount(self) -> None:
        self._sync_animation()

    def on_unmount(self) -> None:
        self._stop_animation()

    def watch_loading(self, loading: bool) -> None:
        super().watch_loading(loading)
        self._sync_animation()

    def watch_empty(self, empty: bool) -> None:
        super().watch_empty(empty)
        self._sync_animation()


__all__ = [
    "DEFAULT_LOADING_TEXT",
    "DEFAULT_EMPTY_TEXT",
    "state_lines",
    "state_text",
    "dim_if_disabled",
    "surface_style",
    "RichWidget",
    "AnimatedWidget",
]
