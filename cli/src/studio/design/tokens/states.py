"""Interaction-state token map shared by every Studio widget.

Runtime outcome states (``success``, ``running`` …) live in
:mod:`studio.design.tokens.palette`.  This module defines the orthogonal
*interaction* states every control must implement (``default``, ``hover``,
``focus``, ``active``, ``selected``, ``disabled``, ``loading``, ``error``,
``empty``) and binds each one to existing semantic colour roles plus a glyph
key.  Widgets resolve these tokens instead of inventing per-widget colours::

    from studio.design.tokens import interaction_state

    state = interaction_state("focus")
    state.fg_token        # "text"
    state.border_token    # "focus_ring"
    state.glyph           # "focused"

Colour is never the only cue: every state carries a glyph key from
``STATE_GLYPHS`` and a human label.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Optional, Union

from .color import Color
from .palette import ThemeName, resolve_color, theme_surface

__all__ = [
    "INTERACTION_STATE_ORDER",
    "INTERACTION_STATES",
    "InteractionState",
    "interaction_state",
    "interaction_state_colors",
    "interaction_states",
]


@dataclass(frozen=True, slots=True)
class InteractionState:
    """One widget interaction state bound to semantic colour roles."""

    name: str
    label: str
    fg_token: str
    bg_token: str
    border_token: str
    glyph: str
    ascii_marker: str
    focus_visible: bool
    interactive: bool
    description: str

    def colors(
        self,
        theme: Union[ThemeName, str, None] = None,
        *,
        on: Optional[Union[Color, str]] = None,
    ) -> dict[str, Color]:
        """Resolved ``fg``/``bg``/``border`` colours for this state."""
        background = theme_surface(theme) if on is None else on
        bg = resolve_color(self.bg_token, theme, on=background)
        return {
            "fg": resolve_color(self.fg_token, theme, on=bg),
            "bg": bg,
            "border": resolve_color(self.border_token, theme, on=bg),
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "fg_token": self.fg_token,
            "bg_token": self.bg_token,
            "border_token": self.border_token,
            "glyph": self.glyph,
            "ascii_marker": self.ascii_marker,
            "focus_visible": self.focus_visible,
            "interactive": self.interactive,
            "description": self.description,
        }


INTERACTION_STATE_ORDER: tuple[str, ...] = (
    "default",
    "hover",
    "focus",
    "active",
    "selected",
    "disabled",
    "loading",
    "error",
    "empty",
)

INTERACTION_STATES: Mapping[str, InteractionState] = MappingProxyType(
    {
        "default": InteractionState(
            "default", "Default",
            "text", "surface", "border",
            "idle", ".", False, True,
            "Idle, enabled control resting on the standard surface.",
        ),
        "hover": InteractionState(
            "hover", "Hover",
            "text", "hover", "border_strong",
            "idle", ".", False, True,
            "Pointer hover; never the only selection cue.",
        ),
        "focus": InteractionState(
            "focus", "Focus",
            "text", "surface", "focus_ring",
            "focused", ">", True, True,
            "Keyboard/pointer focus with a 2 px focus ring and marker.",
        ),
        "active": InteractionState(
            "active", "Active",
            "text", "active", "border_accent",
            "selected", ">", True, True,
            "Pressed or current control with accent border.",
        ),
        "selected": InteractionState(
            "selected", "Selected",
            "text", "selection", "accent_border",
            "selected", ">", False, True,
            "Chosen row/item; paired with a marker and accessible state.",
        ),
        "disabled": InteractionState(
            "disabled", "Disabled",
            "text_subtle", "surface", "border_subtle",
            "disabled", "-", False, False,
            "Unavailable control; label/help explains why.",
        ),
        "loading": InteractionState(
            "loading", "Loading",
            "text_muted", "surface_raised", "border",
            "loading", "...", False, False,
            "Pending content with meaningful text and stable layout.",
        ),
        "error": InteractionState(
            "error", "Error",
            "error", "error_soft", "error",
            "error", "x", True, True,
            "Invalid/failed control naming cause and recovery action.",
        ),
        "empty": InteractionState(
            "empty", "Empty",
            "text_muted", "surface", "border_subtle",
            "idle", ".", False, True,
            "No data yet; explains what appears and offers a next action.",
        ),
    }
)

_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "normal": "default",
        "rest": "default",
        "hovered": "hover",
        "focused": "focus",
        "pressed": "active",
        "current": "active",
        "chosen": "selected",
        "invalid": "error",
        "failed": "error",
        "loading-state": "loading",
        "empty-state": "empty",
    }
)


def interaction_state(name: str = "default") -> InteractionState:
    """Return the :class:`InteractionState` for ``name`` (aliases accepted)."""
    key = str(name or "default").strip().lower().replace("_", "-")
    key = _ALIASES.get(key, key)
    if key not in INTERACTION_STATES:
        raise KeyError(
            f"Unknown interaction state {name!r}; expected one of "
            f"{', '.join(INTERACTION_STATE_ORDER)}"
        )
    return INTERACTION_STATES[key]


def interaction_states() -> dict[str, InteractionState]:
    """All interaction states in canonical order."""
    return {name: INTERACTION_STATES[name] for name in INTERACTION_STATE_ORDER}


def interaction_state_colors(
    name: str = "default",
    theme: Union[ThemeName, str, None] = None,
) -> dict[str, Color]:
    """Resolved ``fg``/``bg``/``border`` colours for one interaction state."""
    return interaction_state(name).colors(theme)
