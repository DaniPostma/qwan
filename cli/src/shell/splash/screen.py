"""Textual screen widget for the QWAN splash / boot sequence.

Exports :class:`SplashScreen` (a ``Screen[SplashResult]``), :class:`SplashApp`
(a minimal standalone app wrapper) and :func:`run_textual_splash`.

The visual structure is shared with the standalone Rich renderer through
:func:`shell.splash.renderer.build_renderable`, so the Textual screen and the
non-TUI Rich path look identical and honour the same config, palette,
reduced-motion and colour-depth settings.
"""

from __future__ import annotations

import os
from typing import Any, Mapping

try:
    from textual import events
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import VerticalScroll
    from textual.message import Message
    from textual.screen import Screen
    from textual.widgets import Static
except Exception as exc:  # pragma: no cover - Textual is a required stack dep
    raise ImportError(
        "Textual is required for shell.splash.screen; use "
        "shell.splash.renderer for the standalone Rich renderer"
    ) from exc

from .config import BuildInfo, SplashConfig, resolve_build_info
from .context import SplashContext
from .motion import MotionSettings, resolve_motion
from .palette import SplashPalette, detect_color_depth, resolve_palette
from .renderer import build_renderable
from .steps import BootSequence, BootSnapshot, SplashResult

RESTORE_ACTION = "restore"
CONTINUE_ACTION = "continue"


class SplashScreen(Screen[SplashResult]):
    """Full-screen boot splash.

    Pressing any key skips the boot sequence (configurable); Ctrl-C cancels
    cleanly; pressing the restore key (default ``r``) requests session restore
    when a resumable session is present.  On completion the screen dismisses
    itself with a :class:`SplashResult` when ``auto_dismiss`` is enabled.
    """

    DEFAULT_CSS = """
    SplashScreen {
        align: left top;
        background: transparent;
    }

    #splash-root {
        width: 100%;
        height: 100%;
        padding: 0;
        background: transparent;
    }

    #splash {
        width: 100%;
        height: auto;
        padding: 0;
        background: transparent;
    }
    """

    BINDINGS = [
        Binding("ctrl+c", "skip_ctrl_c", "Cancel", show=False, priority=True),
        Binding("escape", "skip_key", "Skip", show=False),
        Binding("r", "restore_session", "Restore session", show=False),
    ]

    class Finished(Message):
        """Posted when the splash finishes without auto-dismiss."""

        def __init__(self, result: SplashResult) -> None:
            super().__init__()
            self.result = result

    def __init__(
        self,
        config: SplashConfig | None = None,
        context: SplashContext | None = None,
        *,
        build: BuildInfo | None = None,
        palette: SplashPalette | Mapping[str, Any] | None = None,
        env: Mapping[str, str] | None = None,
        motion: MotionSettings | None = None,
        sequence: BootSequence | None = None,
        auto_dismiss: bool | None = None,
        width: int | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._env = dict(os.environ) if env is None else dict(env)
        self._config_input = config
        self._context = context
        self._build_arg = build
        self._palette_arg = palette
        self._motion_arg = motion
        self._sequence_arg = sequence
        self._auto_dismiss_arg = auto_dismiss
        self._width_override = width

        self._resolved_config: SplashConfig | None = None
        self._resolved_build: BuildInfo | None = None
        self._resolved_palette: SplashPalette | None = None
        self._resolved_context: SplashContext | None = None
        self._resolved_motion: MotionSettings | None = None
        self._sequence: BootSequence | None = None
        self._snapshot: BootSnapshot | None = None
        self._result: SplashResult | None = None
        self._frame = 0
        self._width = 80
        self._timer: Any = None
        self._auto_dismiss = True
        self._mounted = False

    # ---------------------------------------------------------------- lifecycle
    def compose(self) -> ComposeResult:
        with VerticalScroll(id="splash-root"):
            yield Static(id="splash")

    @property
    def result(self) -> SplashResult | None:
        """The result once the splash has finished (also passed to dismiss)."""
        return self._result

    @property
    def sequence(self) -> BootSequence | None:
        return self._sequence

    def on_mount(self) -> None:
        env = self._env
        config = self._config_input or SplashConfig.load(env=env)
        build = (
            config.build
            or self._build_arg
            or resolve_build_info(env=env, version=config.version)
        )
        if isinstance(self._palette_arg, SplashPalette):
            palette = self._palette_arg.override(config.palette_overrides)
        else:
            palette = resolve_palette(config, self._palette_arg)
        context = self._context or SplashContext.resolve(env=env)
        motion = self._motion_arg or resolve_motion(config, env=env, is_tty=True)
        self._resolved_config = config
        self._resolved_build = build
        self._resolved_palette = palette
        self._resolved_context = context
        self._resolved_motion = motion
        self._auto_dismiss = (
            config.auto_dismiss if self._auto_dismiss_arg is None else bool(self._auto_dismiss_arg)
        )
        self._width = self._compute_width()
        self._mounted = True

        if not config.enabled:
            self._result = SplashResult(
                completed=False,
                skipped=True,
                skipped_reason="disabled",
            )
            self.call_after_refresh(self._auto_dismiss_now)
            return

        self._sequence = self._sequence_arg or BootSequence(
            config.steps, duration_scale=config.duration_scale
        )
        if not motion.animated:
            self._sequence.finish_immediately()
            self._snapshot = self._sequence.snapshot()
            self._refresh_view()
            # Show the completed static frame briefly, then finish.
            self.set_timer(0.05, self._complete_static)
            return

        self._sequence.start()
        self._snapshot = self._sequence.snapshot()
        self._refresh_view()
        self._timer = self.set_interval(motion.frame_interval, self._tick)

    def on_unmount(self) -> None:
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None
        self._mounted = False

    def on_resize(self, event: events.Resize) -> None:
        new_width = self._compute_width()
        if new_width != self._width:
            self._width = new_width
            self._refresh_view()

    # ------------------------------------------------------------------- input
    def on_key(self, event: events.Key) -> None:
        if self._result is not None:
            # Finished but kept on screen (auto_dismiss disabled): any key
            # acknowledges and dismisses.
            event.stop()
            event.prevent_default()
            if self._auto_dismiss:
                # Already dismissed; ignore stray keys.
                return
            self.dismiss(self._result)
            return
        key = (event.key or "").lower()
        if key in ("ctrl+c", "ctrl+shift+c"):
            self._handle_ctrl_c()
        elif key == (self._restore_key() or "r") and self._has_session():
            self._handle_restore()
        elif self._config_skip_on_any_key():
            self._handle_skip_key()
        else:
            return
        event.stop()
        event.prevent_default()

    def action_skip_ctrl_c(self) -> None:
        if self._result is not None:
            return
        self._handle_ctrl_c()

    def action_skip_key(self) -> None:
        if self._result is not None:
            return
        if self._config_skip_on_any_key():
            self._handle_skip_key()

    def action_restore_session(self) -> None:
        if self._result is not None:
            return
        if self._has_session():
            self._handle_restore()
        elif self._config_skip_on_any_key():
            self._handle_skip_key()

    def _restore_key(self) -> str:
        config = self._resolved_config or SplashConfig()
        return (config.restore_key or "r").lower()[:1] or "r"

    def _has_session(self) -> bool:
        config = self._resolved_config or SplashConfig()
        context = self._resolved_context
        return bool(
            config.show_session_restore
            and context is not None
            and context.session is not None
        )

    def _config_skip_on_any_key(self) -> bool:
        config = self._resolved_config or SplashConfig()
        return bool(config.skip_on_any_key)

    def _handle_ctrl_c(self) -> None:
        config = self._resolved_config or SplashConfig()
        if not config.skip_on_ctrl_c:
            return
        if self._sequence is not None and not self._sequence.completed:
            self._sequence.skip("ctrl_c")
            self._snapshot = self._sequence.snapshot()
            self._refresh_view()
        self._finish(skipped=True, reason="ctrl_c", action=CONTINUE_ACTION)

    def _handle_skip_key(self) -> None:
        if self._sequence is not None and not self._sequence.completed:
            self._sequence.skip("key")
            self._snapshot = self._sequence.snapshot()
            self._refresh_view()
        self._finish(skipped=True, reason="key", action=CONTINUE_ACTION)

    def _handle_restore(self) -> None:
        if self._sequence is not None and not self._sequence.completed:
            self._sequence.skip("restore")
            self._snapshot = self._sequence.snapshot()
            self._refresh_view()
        self._finish(skipped=True, reason="restore", action=RESTORE_ACTION)

    # ------------------------------------------------------------------ ticking
    def _tick(self) -> None:
        if self._result is not None or self._sequence is None:
            return
        motion = self._resolved_motion
        if motion is None:
            return
        self._frame += 1
        self._snapshot = self._sequence.update(motion.frame_interval)
        self._refresh_view()
        if self._snapshot.completed:
            self._stop_timer()
            self._finish(
                skipped=self._snapshot.skipped,
                reason=self._snapshot.skipped_reason,
                action=CONTINUE_ACTION,
            )

    def _complete_static(self) -> None:
        if self._result is not None or self._sequence is None:
            return
        if not self._sequence.completed:
            self._sequence.finish_immediately()
            self._snapshot = self._sequence.snapshot()
            self._refresh_view()
        self._finish(
            skipped=False,
            reason=None,
            action=CONTINUE_ACTION,
        )

    def _stop_timer(self) -> None:
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None

    def _finish(
        self,
        *,
        skipped: bool,
        reason: str | None,
        action: str,
    ) -> None:
        if self._result is not None or self._sequence is None:
            return
        snapshot = self._sequence.snapshot()
        self._snapshot = snapshot
        result = SplashResult(
            completed=not skipped and not snapshot.failed,
            skipped=skipped,
            skipped_reason=reason,
            elapsed=snapshot.elapsed,
            action=action,
            error=snapshot.error,
            failed=snapshot.failed,
        )
        self._result = result
        self._refresh_view()
        self.post_message(self.Finished(result))
        self._auto_dismiss_now()

    def _auto_dismiss_now(self) -> None:
        if self._auto_dismiss:
            try:
                self.dismiss(self._result)
            except Exception:
                # Screen may already be dismissing; result stays available.
                pass

    # --------------------------------------------------------------- rendering
    def _compute_width(self) -> int:
        config = self._resolved_config or self._config_input or SplashConfig()
        max_width = max(40, int(config.max_width or 96))
        if self._width_override is not None:
            return max(32, min(int(self._width_override), max_width))
        width = 0
        try:
            width = int(self.size.width)
        except Exception:
            width = 0
        if width <= 0:
            try:
                width = int(self.app.size.width)
            except Exception:
                width = 0
        if width <= 0:
            try:
                width = int(self.app.console.width)
            except Exception:
                width = 80
        return max(32, min(width, max_width))

    def _refresh_view(self) -> None:
        if not self._mounted:
            return
        config = self._resolved_config
        palette = self._resolved_palette
        build = self._resolved_build
        motion = self._resolved_motion
        sequence = self._sequence
        if config is None or palette is None or build is None or motion is None or sequence is None:
            return
        snapshot = self._snapshot or sequence.snapshot()
        depth = detect_color_depth(
            config.color_depth,
            env=self._env,
            force_tty=True,
        )
        renderable = build_renderable(
            snapshot,
            config,
            self._resolved_context,
            build,
            palette,
            depth,
            motion,
            width=self._width,
            frame=self._frame,
        )
        try:
            self.query_one("#splash", Static).update(renderable)
        except Exception:
            pass

    # --------------------------------------------------------------- public API
    def fail(self, step_id: str | None = None, message: str = "startup failed") -> None:
        """Mark the boot as failed from a real loader callback."""
        if self._sequence is None:
            return
        self._sequence.fail(step_id, message)
        self._snapshot = self._sequence.snapshot()
        self._refresh_view()
        self._stop_timer()
        self._finish(skipped=False, reason=None, action=CONTINUE_ACTION)

    def skip(self, reason: str = "key", action: str = CONTINUE_ACTION) -> None:
        """Programmatically skip the splash."""
        if self._result is not None:
            return
        if self._sequence is not None and not self._sequence.completed:
            self._sequence.skip(reason)
            self._snapshot = self._sequence.snapshot()
            self._refresh_view()
        self._stop_timer()
        self._finish(skipped=True, reason=reason, action=action)


class SplashApp(App[SplashResult]):
    """Minimal Textual app that shows :class:`SplashScreen` and exits with
    its :class:`SplashResult`."""

    def __init__(
        self,
        config: SplashConfig | None = None,
        context: SplashContext | None = None,
        **screen_kwargs: Any,
    ) -> None:
        super().__init__()
        self._config = config
        self._context = context
        self._screen_kwargs = dict(screen_kwargs)
        self._splash_result: SplashResult | None = None

    def on_mount(self) -> None:
        config = self._config
        context = self._context
        self.push_screen(
            SplashScreen(config=config, context=context, **self._screen_kwargs),
            callback=self._on_splash_dismissed,
        )

    def _on_splash_dismissed(self, result: SplashResult | None) -> None:
        self._splash_result = result
        self.exit(result)

    @property
    def splash_result(self) -> SplashResult | None:
        return self._splash_result


def run_textual_splash(
    config: SplashConfig | None = None,
    context: SplashContext | None = None,
    **screen_kwargs: Any,
) -> SplashResult | None:
    """Run the splash as a standalone Textual app and return its result."""
    app = SplashApp(config=config, context=context, **screen_kwargs)
    app.run()
    result = app.splash_result
    if result is None:
        try:
            result = app.return_value
        except Exception:
            result = None
    return result


__all__ = [
    "SplashScreen",
    "SplashApp",
    "run_textual_splash",
    "RESTORE_ACTION",
    "CONTINUE_ACTION",
]
