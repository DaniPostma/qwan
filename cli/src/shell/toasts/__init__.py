"""Shell toast notification system.

Public surface:

* :class:`Severity`, :class:`Toast`, :class:`ToastAction`,
  :class:`ToastProgress` — data model;
* :class:`ToastConfig`, :class:`OverflowPolicy`, :class:`DedupPolicy` —
  stacking, dedup and timer policy;
* :class:`ToastQueue` — visible/pending stacking primitive;
* :class:`ToastManager` — orchestration of timers, pause/hover, actions,
  progress, history and animations;
* :class:`HistoryStore`, :class:`HistoryRecord` — persistent notification
  history and restoration;
* :class:`RichToastRenderer`, :class:`PlainToastRenderer`,
  :func:`render_notification` — Rich/plain fallback rendering;
* :class:`ToastHost`, :class:`ToastWidget` — Textual container widgets;
* :class:`ToastTokenResolver` — design-token/glyph bridge.

Typical Textual usage::

    from shell.toasts import ToastConfig, ToastManager, ToastHost

    manager = ToastManager(ToastConfig(max_visible=4))
    host = ToastHost(manager)

Typical non-TUI Rich usage::

    from shell.toasts import RichToastRenderer, render_notification
    render_notification("Saved", "checkpoint.qbin", severity="success")
"""

from __future__ import annotations

from .animation import (
    AnimationTrack,
    MotionController,
    MotionSpec,
    detect_reduced_motion,
)
from .config import (
    DedupPolicy,
    OverflowPolicy,
    ToastConfig,
    default_timeouts,
)
from .history import (
    HistoryRecord,
    HistoryStore,
    default_history_path,
    json_safe,
)
from .manager import ToastEvent, ToastManager
from .models import (
    Toast,
    ToastAction,
    ToastPhase,
    ToastProgress,
    ToastState,
    clamp_progress,
    coerce_actions,
    derive_dedup_key,
    new_toast_id,
)
from .queue import ToastQueue
from .render import (
    RICH_AVAILABLE,
    PlainToastRenderer,
    RichToastRenderer,
    action_label,
    format_progress_bar,
    format_remaining,
    render_notification,
)
from .severity import Severity
from .theme import (
    SeverityStyle,
    ToastTokenResolver,
    ascii_mode_enabled,
    get_token_resolver,
    set_token_resolver,
)
from .widget import TEXTUAL_AVAILABLE, ToastHost, ToastWidget

__version__ = "1.0.0"

__all__ = [
    "AnimationTrack",
    "DedupPolicy",
    "HistoryRecord",
    "HistoryStore",
    "MotionController",
    "MotionSpec",
    "OverflowPolicy",
    "PlainToastRenderer",
    "RICH_AVAILABLE",
    "RichToastRenderer",
    "Severity",
    "SeverityStyle",
    "TEXTUAL_AVAILABLE",
    "Toast",
    "ToastAction",
    "ToastConfig",
    "ToastEvent",
    "ToastHost",
    "ToastManager",
    "ToastPhase",
    "ToastProgress",
    "ToastQueue",
    "ToastState",
    "ToastTokenResolver",
    "ToastWidget",
    "__version__",
    "action_label",
    "ascii_mode_enabled",
    "clamp_progress",
    "coerce_actions",
    "default_history_path",
    "default_timeouts",
    "derive_dedup_key",
    "detect_reduced_motion",
    "format_progress_bar",
    "format_remaining",
    "get_token_resolver",
    "json_safe",
    "new_toast_id",
    "render_notification",
    "set_token_resolver",
]
