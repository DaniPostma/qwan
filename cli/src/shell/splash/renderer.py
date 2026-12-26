"""Standalone Rich renderer and boot loop for the QWAN splash.

Public entry points:

* :func:`build_renderable` — pure Rich renderable for a snapshot (also used by
  the Textual screen for consistent visuals).
* :func:`run_boot` — animated or static boot experience with skip-on-any-key
  and Ctrl-C handling; returns :class:`SplashResult`.
* :func:`render_splash` / :func:`print_splash` — one-shot static render for
  non-interactive callers.
* :func:`render_plain_text` — uncoloured text fallback for logs/CI.

The standalone renderer never raises on missing terminal capabilities and
degrades to static output when animation is disabled, reduced, or unavailable.
"""

from __future__ import annotations

import os
import signal
import sys
import textwrap
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, TextIO

from rich.align import Align
from rich.console import Console, Group, RenderableType
from rich.padding import Padding
from rich.text import Text

from .brand import (
    gradient_stops,
    render_banner_plain,
    rich_key_hint,
    rich_tagline,
    rich_version_chip,
    rich_wordmark,
)
from .config import BuildInfo, ColorDepth, SplashConfig, resolve_build_info
from .context import SplashContext
from .motion import MotionSettings, progress_bar, resolve_motion, spinner_glyph
from .palette import SplashPalette, detect_color_depth, resolve_palette
from .steps import BootSequence, BootSnapshot, SplashResult, StepStatus, StepView

_RICH_COLOR_SYSTEM = {
    ColorDepth.TRUECOLOR: "truecolor",
    ColorDepth.ANSI256: "256",
    ColorDepth.ANSI16: "standard",
    ColorDepth.MONO: None,
}


# --------------------------------------------------------------------- helpers
def _is_tty(stream: Any) -> bool:
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def _console_for(
    stream: TextIO | None,
    depth: ColorDepth,
    is_tty: bool,
    width: int | None = None,
) -> Console:
    return Console(
        file=stream or sys.stdout,
        force_terminal=is_tty and depth != ColorDepth.MONO,
        no_color=depth == ColorDepth.MONO,
        color_system=_RICH_COLOR_SYSTEM.get(depth),
        width=width,
        soft_wrap=False,
        highlight=False,
        emoji=False,
    )


def _resolved_console(
    console: Console | None,
    stream: TextIO | None,
    depth: ColorDepth,
    is_tty: bool,
) -> Console:
    if console is not None:
        return console
    return _console_for(stream, depth, is_tty)


def _effective_width(console: Console, config: SplashConfig) -> int:
    try:
        raw = int(console.size.width)
    except Exception:
        raw = 80
    if raw <= 0:
        raw = 80
    upper = max(40, int(config.max_width or 96))
    return max(32, min(raw, upper))


def _styled_len(text: Text) -> int:
    return len(text.plain)


def _status_marker(
    step: StepView,
    index: int,
    motion: MotionSettings,
    frame: int,
    palette: SplashPalette,
    depth: ColorDepth,
) -> tuple[str, str]:
    if step.status == StepStatus.DONE:
        glyph = "OK" if motion.ascii_only else "✔"
        return glyph, palette.rich_style("success", depth)
    if step.status == StepStatus.SKIPPED:
        glyph = "-" if motion.ascii_only else "↷"
        return glyph, palette.rich_style("dim", depth)
    if step.status == StepStatus.FAILED:
        glyph = "x" if motion.ascii_only else "✖"
        return glyph, palette.rich_style("error", depth)
    if step.status == StepStatus.RUNNING:
        if motion.animated:
            glyph = spinner_glyph(frame + index, motion)
        else:
            glyph = ">" if motion.ascii_only else "▸"
        return glyph, palette.rich_style("accent", depth)
    glyph = "." if motion.ascii_only else "○"
    return glyph, palette.rich_style("dim", depth)


def _inline_commands(text: str, palette: SplashPalette, depth: ColorDepth) -> Text:
    """Style `backticked` commands and hint keys inside a sentence."""
    out = Text()
    muted = palette.rich_style("muted", depth)
    accent = palette.rich_style("accent", depth)
    bold = depth != ColorDepth.MONO
    parts = text.split("`")
    for index, part in enumerate(parts):
        if not part:
            continue
        if index % 2 == 1:
            out.append(part, style=f"bold {accent}".strip() if bold else "")
        else:
            out.append(part, style=muted)
    return out


def _render_steps(
    snapshot: BootSnapshot,
    config: SplashConfig,
    palette: SplashPalette,
    depth: ColorDepth,
    motion: MotionSettings,
    width: int,
    frame: int,
) -> list[RenderableType]:
    items: list[RenderableType] = []
    if not config.show_steps or not snapshot.steps:
        return items
    label_width = max(16, min(28, width - 34))
    detail_budget = max(6, width - label_width - 30)
    for index, step in enumerate(snapshot.steps):
        line = Text()
        marker, marker_style = _status_marker(step, index, motion, frame, palette, depth)
        text_style = palette.rich_style("text", depth)
        muted = palette.rich_style("muted", depth)
        dim = palette.rich_style("dim", depth)
        accent = palette.rich_style("accent", depth)
        error = palette.rich_style("error", depth)
        line.append("  ")
        line.append(marker, style=f"bold {marker_style}".strip())
        line.append("  ")
        label = step.label
        if len(label) > label_width:
            label = label[: max(1, label_width - 1)] + "…"
        padded = label.ljust(label_width)
        if step.status == StepStatus.RUNNING:
            label_style = f"bold {text_style}".strip()
        elif step.status == StepStatus.FAILED:
            label_style = f"bold {error}".strip()
        elif step.status == StepStatus.DONE:
            label_style = text_style
        else:
            label_style = dim
        line.append(padded, style=label_style)
        line.append("  ")
        if step.status == StepStatus.RUNNING:
            if config.show_progress:
                bar_width = max(6, min(12, width - label_width - 14))
                bar = progress_bar(step.progress, bar_width, motion=motion, include_edges=True)
                line.append(bar, style=accent)
                line.append(f" {int(round(step.progress * 100)):3d}%", style=accent)
            if step.detail and detail_budget > 8 and width >= 64:
                detail = step.detail
                if len(detail) > detail_budget:
                    detail = detail[: detail_budget - 1] + "…"
                line.append(f"  {detail}", style=muted)
        elif step.status == StepStatus.FAILED:
            message = step.error or "failed"
            if len(message) > max(8, width - label_width - 8):
                message = message[: max(7, width - label_width - 9)] + "…"
            line.append(message, style=error)
        elif step.status == StepStatus.SKIPPED:
            line.append("skipped", style=dim)
        elif step.status == StepStatus.DONE:
            if step.detail and width >= 78 and len(step.detail) <= detail_budget:
                line.append(step.detail, style=dim)
        items.append(line)
    return items


def _render_overall_progress(
    snapshot: BootSnapshot,
    config: SplashConfig,
    palette: SplashPalette,
    depth: ColorDepth,
    motion: MotionSettings,
    width: int,
) -> RenderableType | None:
    if not config.show_progress or not snapshot.steps:
        return None
    bar_width = max(10, min(36, width - 18))
    line = Text()
    accent = palette.rich_style("accent", depth)
    muted = palette.rich_style("muted", depth)
    line.append("  ")
    line.append(
        progress_bar(snapshot.progress, bar_width, motion=motion, include_edges=True),
        style=accent,
    )
    line.append(f" {int(round(snapshot.progress * 100)):3d}%", style=f"bold {accent}".strip())
    label = snapshot.active_label
    if snapshot.failed:
        label = "boot failed"
    elif snapshot.skipped:
        reason = snapshot.skipped_reason or "skip"
        label = "boot skipped" + (f" · {reason}" if reason else "")
    elif snapshot.completed:
        label = "ready"
    if label and width >= 50:
        line.append("  ")
        line.append(label, style=muted)
    return line


def _render_hints(
    config: SplashConfig,
    context: SplashContext | None,
    palette: SplashPalette,
    depth: ColorDepth,
    motion: MotionSettings,
    width: int,
) -> list[RenderableType]:
    items: list[RenderableType] = []
    if context is None:
        return items
    accent = palette.rich_style("accent", depth)
    muted = palette.rich_style("muted", depth)
    dim = palette.rich_style("dim", depth)
    text_style = palette.rich_style("text", depth)

    # First-run onboarding hint.
    if config.show_onboarding and context.onboarding.show_hint:
        header = Text()
        header.append("  " + ("*" if motion.ascii_only else "◆") + " ", style=accent)
        header.append("First run", style=f"bold {accent}".strip())
        items.append(header)
        wrapped = textwrap.fill(config.onboarding_hint, width=max(24, width - 6))
        for line in wrapped.splitlines():
            hint = Text("    ")
            hint.append_text(_inline_commands(line, palette, depth))
            items.append(hint)

    # Session restore hint.
    if config.show_session_restore and context.session is not None:
        session = context.session
        line = Text("  ")
        line.append(("R" if motion.ascii_only else "↻") + " ", style=f"bold {accent}".strip())
        line.append(session.title, style=f"bold {text_style}".strip())
        if session.detail:
            detail_budget = max(12, width - 50)
            detail = session.detail
            if len(detail) > detail_budget:
                detail = detail[: detail_budget - 1] + "…"
            line.append(f" · {detail}", style=muted)
        if config.restore_key:
            line.append("  ")
            line.append_text(rich_key_hint(config.restore_key, "restore", palette, depth))
        items.append(line)

    # Recent workspaces.
    if config.show_recent_workspace and context.recent_workspaces:
        limit = max(1, int(config.recent_workspace_limit or 3))
        recent = context.recent_workspaces[:limit]
        header = Text("  ")
        header.append("Recent workspaces", style=f"bold {accent}".strip())
        items.append(header)
        for workspace in recent:
            line = Text("    ")
            line.append("• " if not motion.ascii_only else "- ", style=accent)
            line.append(workspace.display_name, style=text_style)
            detail = workspace.detail
            budget = max(10, width - 12 - len(workspace.display_name))
            if len(detail) > budget:
                detail = "…" + detail[-(budget - 1):] if budget > 1 else detail[:budget]
            line.append(f"  {detail}", style=dim)
            items.append(line)

    # Arbitrary notes supplied by the caller.
    for note in context.notes:
        line = Text("  ")
        line.append("· ", style=dim)
        line.append(note, style=muted)
        items.append(line)
    return items


def _section_gap() -> Text:
    return Text("")


def build_renderable(
    snapshot: BootSnapshot,
    config: SplashConfig,
    context: SplashContext | None,
    build: BuildInfo,
    palette: SplashPalette,
    depth: ColorDepth,
    motion: MotionSettings,
    *,
    width: int = 80,
    frame: int = 0,
) -> RenderableType:
    """Build the complete Rich renderable for a boot snapshot."""
    content_width = max(24, width - 4)
    ascii_only = motion.ascii_only or config.ascii_only
    elements: list[RenderableType] = []

    # Header: wordmark, tagline, version/build chip.
    header = Text()
    has_header = False
    if config.show_banner:
        header.append_text(
            rich_wordmark(
                config,
                palette,
                depth,
                width=content_width,
                ascii_only=ascii_only,
                motion=motion,
            )
        )
        has_header = True
    if config.show_tagline and config.tagline:
        if has_header:
            header.append("\n")
        header.append_text(rich_tagline(config, palette, depth))
        has_header = True
    info_text = _build_info_text(config, build, palette, depth)
    if info_text is not None:
        if has_header:
            header.append("\n")
        header.append_text(info_text)
        has_header = True
    if has_header:
        elements.append(header)

    # Boot steps and progress.
    week_gap = _section_gap()
    if config.show_steps and snapshot.steps:
        elements.append(week_gap)
        steps = _render_steps(
            snapshot,
            config,
            palette,
            depth,
            motion,
            content_width,
            frame,
        )
        elements.extend(steps)
        overall = _render_overall_progress(
            snapshot, config, palette, depth, motion, content_width
        )
        if overall is not None:
            elements.append(week_gap)
            elements.append(overall)
        if snapshot.failed and snapshot.error:
            error = Text()
            error.append("  " + ("!" if ascii_only else "✖") + " ", style=f"bold {palette.rich_style('error', depth)}".strip())
            error.append(snapshot.error, style=palette.rich_style("error", depth))
            elements.append(error)

    # Context hints.
    hints = _render_hints(config, context, palette, depth, motion, content_width)
    if config.show_hints and hints:
        elements.append(week_gap)
        elements.extend(hints)

    # Skip footer.
    if config.show_skip_hint and motion.animated and not snapshot.completed:
        elements.append(week_gap)
        footer = Text("  ")
        if config.skip_on_any_key:
            footer.append_text(rich_key_hint("any key", "skip", palette, depth))
            if config.skip_on_ctrl_c:
                footer.append("   ")
        if config.skip_on_ctrl_c:
            footer.append_text(rich_key_hint("Ctrl-C", "cancel", palette, depth))
        if config.show_session_restore and context is not None and context.session is not None:
            footer.append("   ")
            footer.append_text(
                rich_key_hint(config.restore_key, "restore session", palette, depth)
            )
        elements.append(footer)

    if not elements:
        elements.append(Text("QWAN"))
    return Padding(Group(*elements), (1, 2, 0, 2))


def _build_info_text(
    config: SplashConfig,
    build: BuildInfo,
    palette: SplashPalette,
    depth: ColorDepth,
) -> Text | None:
    if not config.show_version_chip and not config.show_build_info:
        return None
    if config.show_version_chip:
        return rich_version_chip(
            build,
            palette,
            depth,
            show_build_info=config.show_build_info,
        )
    line = Text()
    muted = palette.rich_style("dim", depth)
    line.append("  " + (build.build_line or build.version_label), style=muted)
    return line


def render_plain_text(
    snapshot: BootSnapshot,
    config: SplashConfig,
    context: SplashContext | None,
    build: BuildInfo,
    *,
    width: int = 80,
) -> str:
    """Uncoloured text rendering for logs, CI and accessibility fallbacks."""
    content_width = max(30, width - 4)
    lines: list[str] = [render_banner_plain(config, width=content_width, build=build), ""]
    if config.show_steps and snapshot.steps:
        for step in snapshot.steps:
            if step.status == StepStatus.DONE:
                marker = "[ok]"
            elif step.status == StepStatus.SKIPPED:
                marker = "[--]"
            elif step.status == StepStatus.FAILED:
                marker = "[!!]"
            elif step.status == StepStatus.RUNNING:
                marker = "[..]"
            else:
                marker = "[  ]"
            line = f"  {marker} {step.label}"
            if step.status == StepStatus.RUNNING:
                bar_w = max(8, min(20, content_width - len(step.label) - 16))
                line += " " + progress_bar(
                    step.progress, bar_w, motion=resolve_motion(is_tty=False), include_edges=True
                )
                line += f" {int(round(step.progress * 100)):3d}%"
            elif step.status == StepStatus.FAILED:
                line += f"  {step.error or 'failed'}"
            elif step.status == StepStatus.SKIPPED:
                line += "  skipped"
            lines.append(line)
        if config.show_progress:
            bar_w = min(36, max(10, content_width - 12))
            overall = progress_bar(snapshot.progress, bar_w, motion=resolve_motion(is_tty=False), include_edges=True)
            lines.append(f"  {overall} {int(round(snapshot.progress * 100)):3d}%")
    if context is not None:
        if config.show_onboarding and context.onboarding.show_hint:
            lines.append("")
            lines.append("  First run")
            for wrapped in textwrap.fill(config.onboarding_hint, width=max(24, content_width - 6)).splitlines():
                lines.append(f"    {wrapped}")
        if config.show_session_restore and context.session is not None:
            session = context.session
            lines.append("")
            line = f"  Resume: {session.title}"
            if session.detail:
                line += f" - {session.detail}"
            if config.restore_key:
                line += f" (press {config.restore_key} to restore)"
            lines.append(line)
        if config.show_recent_workspace and context.recent_workspaces:
            lines.append("")
            lines.append("  Recent workspaces")
            for workspace in context.recent_workspaces[: max(1, config.recent_workspace_limit)]:
                lines.append(f"    - {workspace.display_name}: {workspace.detail}")
    if snapshot.failed and snapshot.error:
        lines.append("")
        lines.append(f"  Error: {snapshot.error}")
    if snapshot.skipped:
        lines.append("")
        lines.append(f"  Boot skipped ({snapshot.skipped_reason or 'skip'})")
    return "\n".join(lines)


# ---------------------------------------------------------------- static render
def _prepare(
    config: SplashConfig | None,
    env: Mapping[str, str] | None,
    build: BuildInfo | None,
    palette: SplashPalette | Mapping[str, Any] | None,
) -> tuple[SplashConfig, BuildInfo, SplashPalette]:
    env = os.environ if env is None else env
    config = config or SplashConfig.load(env=env)
    resolved_build = (
        config.build
        or build
        or resolve_build_info(env=env, version=config.version)
    )
    if isinstance(palette, SplashPalette):
        resolved_palette = palette.override(config.palette_overrides)
    else:
        resolved_palette = resolve_palette(config, palette)
    return config, resolved_build, resolved_palette


def render_splash(
    console: Console | None = None,
    config: SplashConfig | None = None,
    context: SplashContext | None = None,
    *,
    build: BuildInfo | None = None,
    palette: SplashPalette | Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    snapshot: BootSnapshot | None = None,
    sequence: BootSequence | None = None,
    motion: MotionSettings | None = None,
    stream: TextIO | None = None,
    interactive: bool | None = None,
    width: int | None = None,
    plain: bool = False,
) -> SplashResult:
    """Print a one-shot (static) splash frame and return its result."""
    env = os.environ if env is None else env
    config, build_info, resolved_palette = _prepare(config, env, build, palette)
    if not config.enabled:
        return SplashResult(completed=False, skipped=True, skipped_reason="disabled")
    if context is None:
        context = SplashContext.resolve(env=env)
    if snapshot is None:
        seq = sequence or BootSequence(config.steps, duration_scale=config.duration_scale)
        snapshot = seq.snapshot() if seq.completed else seq.finish_immediately()
    stream = stream or (console.file if console is not None else sys.stdout)
    is_tty = _is_tty(stream) if interactive is None else bool(interactive)
    depth = detect_color_depth(
        config.color_depth, env=env, stream=stream, force_tty=is_tty
    )
    motion_settings = motion or resolve_motion(config, env=env, is_tty=False)
    if plain or depth == ColorDepth.MONO:
        text = render_plain_text(
            snapshot,
            config,
            context,
            build_info,
            width=width or 80,
        )
        out = stream
        out.write(text + "\n")
        try:
            out.flush()
        except Exception:
            pass
    else:
        active_console = _resolved_console(console, stream, depth, is_tty)
        render_width = width or _effective_width(active_console, config)
        renderable = build_renderable(
            snapshot,
            config,
            context,
            build_info,
            resolved_palette,
            depth,
            motion_settings,
            width=render_width,
            frame=0,
        )
        active_console.print(renderable)
    return SplashResult(
        completed=not snapshot.skipped and not snapshot.failed,
        skipped=snapshot.skipped,
        skipped_reason=snapshot.skipped_reason,
        elapsed=snapshot.elapsed,
        action="continue",
        error=snapshot.error,
        failed=snapshot.failed,
    )


print_splash = render_splash


# ------------------------------------------------------------------ key watch
class _SkipController:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reason: str | None = None
        self.action: str = "continue"

    def skip(self, reason: str, action: str = "continue") -> None:
        with self._lock:
            if self.reason is None:
                self.reason = reason
                self.action = action

    @property
    def triggered(self) -> bool:
        with self._lock:
            return self.reason is not None

    def snapshot(self) -> tuple[str | None, str]:
        with self._lock:
            return self.reason, self.action


class _KeyWatcher:
    """Best-effort non-blocking stdin key watcher for terminal skip.

    Uses termios + select on POSIX and msvcrt on Windows.  Failures are
    swallowed: if key reading is unavailable, Ctrl-C still works.
    """

    def __init__(
        self,
        on_key: Callable[[str], None],
        stream: TextIO | None = None,
    ) -> None:
        self._on_key = on_key
        self._stream = stream or sys.stdin
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._fd: int | None = None
        self._old_termios: Any = None
        self._active = False

    def start(self) -> bool:
        if self._thread is not None:
            return self._active
        try:
            if not self._stream.isatty():
                return False
        except Exception:
            return False
        self._thread = threading.Thread(
            target=self._run,
            name="qwan-splash-keywatch",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.4)
        self._restore()

    def _restore(self) -> None:
        if self._active and self._fd is not None and self._old_termios is not None:
            try:
                import termios

                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old_termios)
            except Exception:
                pass
        self._active = False

    def _run(self) -> None:
        if os.name == "nt":
            self._run_windows()
        else:
            self._run_posix()

    def _run_windows(self) -> None:
        try:
            import msvcrt
        except Exception:
            return
        while not self._stop.is_set():
            try:
                if msvcrt.kbhit():
                    char = msvcrt.getwch()
                    if char:
                        self._on_key(char)
                        continue
            except Exception:
                return
            self._stop.wait(0.04)

    def _run_posix(self) -> None:
        try:
            import select
            import termios
            import tty

            fd = self._stream.fileno()
            old = termios.tcgetattr(fd)
        except Exception:
            return
        self._fd = fd
        self._old_termios = old
        try:
            tty.setcbreak(fd)
            self._active = True
            while not self._stop.is_set():
                try:
                    ready, _, _ = select.select([fd], [], [], 0.04)
                except Exception:
                    break
                if not ready or self._stop.is_set():
                    continue
                try:
                    data = os.read(fd, 1)
                except OSError:
                    break
                if not data:
                    break
                char = data.decode("utf-8", errors="ignore")
                if char:
                    self._on_key(char)
        finally:
            self._restore()


# ------------------------------------------------------------------- run boot
def run_boot(
    console: Console | None = None,
    config: SplashConfig | None = None,
    context: SplashContext | None = None,
    *,
    build: BuildInfo | None = None,
    palette: SplashPalette | Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    stream: TextIO | None = None,
    stdin: TextIO | None = None,
    interactive: bool | None = None,
    motion: MotionSettings | None = None,
    sequence: BootSequence | None = None,
    width: int | None = None,
    plain: bool = False,
    watch_keys: bool = True,
) -> SplashResult:
    """Run the standalone splash/boot experience.

    Animated mode shows a live boot sequence, skips on any key (or ``r`` to
    restore when a session is available) and exits cleanly on Ctrl-C.
    Reduced/static mode prints a single completed frame with no animation.
    Returns a :class:`SplashResult`; never leaves the terminal in raw mode.
    """
    env = os.environ if env is None else env
    config, build_info, resolved_palette = _prepare(config, env, build, palette)
    if not config.enabled:
        return SplashResult(completed=False, skipped=True, skipped_reason="disabled")
    if context is None:
        context = SplashContext.resolve(env=env)
    stream = stream or (console.file if console is not None else sys.stdout)
    is_tty = _is_tty(stream) if interactive is None else bool(interactive)
    depth = detect_color_depth(
        config.color_depth, env=env, stream=stream, force_tty=is_tty
    )
    motion_settings = motion or resolve_motion(config, env=env, is_tty=is_tty)

    # Non-animated (static / reduced motion / non-TTY / plain) -> one frame.
    if not motion_settings.animated or plain or depth == ColorDepth.MONO:
        return render_splash(
            console=console,
            config=config,
            context=context,
            build=build_info,
            palette=resolved_palette,
            env=env,
            sequence=sequence,
            motion=motion_settings,
            stream=stream,
            interactive=interactive,
            width=width,
            plain=plain,
        )

    active_console = _resolved_console(console, stream, depth, is_tty)
    render_width = width or _effective_width(active_console, config)
    seq = sequence or BootSequence(config.steps, duration_scale=config.duration_scale)
    controller = _SkipController()
    restore_key = (config.restore_key or "r").lower()[:1] or "r"
    has_session = bool(
        config.show_session_restore and context is not None and context.session is not None
    )

    def on_key(char: str) -> None:
        if char == "\x03":
            if config.skip_on_ctrl_c:
                controller.skip("ctrl_c", "continue")
            return
        key = char.lower()
        if key == restore_key and has_session:
            controller.skip("restore", "restore")
            return
        if config.skip_on_any_key:
            controller.skip("key", "continue")

    watcher: _KeyWatcher | None = None
    if watch_keys and interactive is not False:
        watcher = _KeyWatcher(on_key, stdin or sys.stdin)
        watcher.start()

    previous_handler: Any = None
    handler_installed = False
    if threading.current_thread() is threading.main_thread():
        def _sigint(_signum: int, _frame: Any) -> None:
            if config.skip_on_ctrl_c:
                controller.skip("ctrl_c", "continue")

        try:
            previous_handler = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, _sigint)
            handler_installed = True
        except Exception:
            handler_installed = False

    frame = 0
    started_at = time.monotonic()
    snapshot = seq.snapshot()
    try:
        from rich.live import Live

        with Live(
            build_renderable(
                snapshot,
                config,
                context,
                build_info,
                resolved_palette,
                depth,
                motion_settings,
                width=render_width,
                frame=0,
            ),
            console=active_console,
            auto_refresh=False,
            transient=False,
            screen=False,
            vertical_overflow="visible",
        ) as live:
            seq.start()
            snapshot = seq.snapshot()
            live.update(
                build_renderable(
                    snapshot,
                    config,
                    context,
                    build_info,
                    resolved_palette,
                    depth,
                    motion_settings,
                    width=render_width,
                    frame=frame,
                ),
                refresh=True,
            )
            while not controller.triggered:
                if snapshot.completed:
                    elapsed_real = time.monotonic() - started_at
                    if elapsed_real >= max(0.0, float(config.min_display or 0.0)):
                        break
                time.sleep(motion_settings.frame_interval)
                frame += 1
                if controller.triggered:
                    break
                if not snapshot.completed:
                    snapshot = seq.update(motion_settings.frame_interval)
                live.update(
                    build_renderable(
                        snapshot,
                        config,
                        context,
                        build_info,
                        resolved_palette,
                        depth,
                        motion_settings,
                        width=render_width,
                        frame=frame,
                    ),
                    refresh=True,
                )
            if controller.triggered:
                reason, action = controller.snapshot()
                snapshot = seq.skip(reason or "key")
                live.update(
                    build_renderable(
                        snapshot,
                        config,
                        context,
                        build_info,
                        resolved_palette,
                        depth,
                        motion_settings,
                        width=render_width,
                        frame=frame,
                    ),
                    refresh=True,
                )
    except KeyboardInterrupt:
        if config.skip_on_ctrl_c:
            if not controller.triggered:
                controller.skip("ctrl_c", "continue")
            reason, action = controller.snapshot()
            if not seq.completed:
                snapshot = seq.skip(reason or "ctrl_c")
            elif seq.skipped:
                snapshot = seq.snapshot()
            controller_action = action or "continue"
            return SplashResult(
                completed=False,
                skipped=True,
                skipped_reason=reason or "ctrl_c",
                elapsed=time.monotonic() - started_at,
                action=controller_action,
                error=seq.snapshot().error,
                failed=seq.failed,
            )
        raise
    finally:
        if watcher is not None:
            watcher.stop()
        if handler_installed:
            try:
                signal.signal(signal.SIGINT, previous_handler)
            except Exception:
                pass

    reason, action = controller.snapshot()
    elapsed = time.monotonic() - started_at
    if seq.skipped:
        return SplashResult(
            completed=False,
            skipped=True,
            skipped_reason=reason or seq.snapshot().skipped_reason,
            elapsed=elapsed,
            action=action,
            error=seq.snapshot().error,
            failed=seq.failed,
        )
    snapshot = seq.snapshot()
    return SplashResult(
        completed=not snapshot.failed,
        skipped=False,
        skipped_reason=None,
        elapsed=elapsed,
        action=action,
        error=snapshot.error,
        failed=snapshot.failed,
    )


class SplashRenderer:
    """Reusable standalone Rich splash renderer.

    Resolves config/palette/build/context once and can render individual
    snapshots (``renderable``), print a static frame (``static``) or run the
    animated boot loop (``run``).  Useful when a caller already owns a Rich
    :class:`~rich.console.Console`.
    """

    def __init__(
        self,
        console: Console | None = None,
        config: SplashConfig | None = None,
        context: SplashContext | None = None,
        *,
        build: BuildInfo | None = None,
        palette: SplashPalette | Mapping[str, Any] | None = None,
        env: Mapping[str, str] | None = None,
        stream: TextIO | None = None,
        interactive: bool | None = None,
        motion: MotionSettings | None = None,
        width: int | None = None,
        plain: bool = False,
    ) -> None:
        self.env = dict(os.environ) if env is None else dict(env)
        self.config, self.build, self.palette = _prepare(config, self.env, build, palette)
        self.context = context or SplashContext.resolve(env=self.env)
        self.console = console
        self.stream = stream or (console.file if console is not None else sys.stdout)
        self.interactive = (
            bool(interactive) if interactive is not None else _is_tty(self.stream)
        )
        self.width = width
        self.plain = plain
        self.depth = detect_color_depth(
            self.config.color_depth,
            env=self.env,
            stream=self.stream,
            force_tty=self.interactive,
        )
        self.motion = motion or resolve_motion(
            self.config,
            env=self.env,
            is_tty=self.interactive,
        )

    def renderable(
        self,
        snapshot: BootSnapshot | None = None,
        *,
        width: int | None = None,
        frame: int = 0,
        sequence: BootSequence | None = None,
    ) -> RenderableType:
        """Build the Rich renderable for ``snapshot`` (or a completed boot)."""
        if snapshot is None:
            seq = sequence or BootSequence(
                self.config.steps, duration_scale=self.config.duration_scale
            )
            snapshot = seq.snapshot() if seq.completed else seq.finish_immediately()
        if width is None:
            if self.width is not None:
                render_width = self.width
            else:
                active_console = self.console or _console_for(
                    self.stream, self.depth, self.interactive
                )
                render_width = _effective_width(active_console, self.config)
        else:
            render_width = width
        return build_renderable(
            snapshot,
            self.config,
            self.context,
            self.build,
            self.palette,
            self.depth,
            self.motion,
            width=render_width,
            frame=frame,
        )

    def plain_text(
        self,
        snapshot: BootSnapshot | None = None,
        *,
        width: int | None = None,
        sequence: BootSequence | None = None,
    ) -> str:
        if snapshot is None:
            seq = sequence or BootSequence(
                self.config.steps, duration_scale=self.config.duration_scale
            )
            snapshot = seq.snapshot() if seq.completed else seq.finish_immediately()
        return render_plain_text(
            snapshot,
            self.config,
            self.context,
            self.build,
            width=width or self.width or 80,
        )

    def static(
        self,
        snapshot: BootSnapshot | None = None,
        *,
        sequence: BootSequence | None = None,
    ) -> SplashResult:
        """Print one completed frame and return the splash result."""
        return render_splash(
            console=self.console,
            config=self.config,
            context=self.context,
            build=self.build,
            palette=self.palette,
            env=self.env,
            snapshot=snapshot,
            sequence=sequence,
            motion=self.motion,
            stream=self.stream,
            interactive=self.interactive,
            width=self.width,
            plain=self.plain,
        )

    def run(
        self,
        *,
        sequence: BootSequence | None = None,
        watch_keys: bool = True,
    ) -> SplashResult:
        """Run the splash (animated when motion permits, static otherwise)."""
        return run_boot(
            console=self.console,
            config=self.config,
            context=self.context,
            build=self.build,
            palette=self.palette,
            env=self.env,
            stream=self.stream,
            interactive=self.interactive,
            motion=self.motion,
            sequence=sequence,
            width=self.width,
            plain=self.plain,
            watch_keys=watch_keys,
        )


__all__ = [
    "build_renderable",
    "render_plain_text",
    "render_splash",
    "print_splash",
    "run_boot",
    "SplashRenderer",
]
