"""Run 4 Studio toast and notification system.

Public surface:

* :class:`NotificationSystem` - facade for hosts (push, tick, keys, mouse,
  render, plain fallback).
* :class:`ToastQueue` - framework-free stack, dwell timers, actions, history,
  persistence, and restore.
* :class:`NotificationCenter` - filterable history overlay state.
* :class:`NotificationStore` - optional atomic JSON persistence.
* :class:`SoundPolicy` / :class:`SoundController` - opt-in sound hooks, off by
  default unless enabled explicitly or with ``QWAN_STUDIO_SOUND``.
* Renderers :func:`draw_toast_stack`, :func:`draw_center`, and
  :func:`render_scene` using shell theme tokens and glyphs.
"""

from __future__ import annotations

from .center import SEVERITY_FILTER_ORDER, NotificationCenter
from .controller import MouseEvent, NotificationSystem
from .help import (
    CENTER_HELP_LINES,
    CENTER_SHORTCUTS,
    TOAST_HELP_LINES,
    TOAST_SHORTCUTS,
    center_help_lines,
    help_text,
    shortcut_rows,
    toast_help_lines,
)
from .models import (
    NotificationSummary,
    Severity,
    Toast,
    ToastAction,
    ToastConfig,
    effective_shortcuts,
    short_timestamp,
    utc_now_iso,
)
from .queue import ActionResult, ToastQueue
from .render import (
    SEVERITY_TOKENS,
    ToastActionHit,
    ToastRenderKit,
    center_plain_lines,
    draw_center,
    draw_toast_stack,
    make_kit,
    render_center_plain,
    render_scene,
    render_toast_stack_plain,
    toast_action_layout,
    toast_plain_lines,
)
from .sound import SoundController, SoundEvent, SoundHook, SoundPolicy
from .store import (
    MAX_STORED_RECORDS,
    STORE_VERSION,
    NotificationStore,
    default_store_path,
)

__all__ = [
    "ActionResult",
    "CENTER_HELP_LINES",
    "CENTER_SHORTCUTS",
    "MAX_STORED_RECORDS",
    "MouseEvent",
    "NotificationCenter",
    "NotificationStore",
    "NotificationSummary",
    "NotificationSystem",
    "SEVERITY_FILTER_ORDER",
    "SEVERITY_TOKENS",
    "STORE_VERSION",
    "Severity",
    "SoundController",
    "SoundEvent",
    "SoundHook",
    "SoundPolicy",
    "TOAST_HELP_LINES",
    "TOAST_SHORTCUTS",
    "Toast",
    "ToastAction",
    "ToastActionHit",
    "ToastConfig",
    "ToastQueue",
    "ToastRenderKit",
    "center_help_lines",
    "center_plain_lines",
    "default_store_path",
    "draw_center",
    "draw_toast_stack",
    "effective_shortcuts",
    "help_text",
    "make_kit",
    "render_center_plain",
    "render_scene",
    "render_toast_stack_plain",
    "short_timestamp",
    "shortcut_rows",
    "toast_action_layout",
    "toast_help_lines",
    "toast_plain_lines",
    "utc_now_iso",
]
