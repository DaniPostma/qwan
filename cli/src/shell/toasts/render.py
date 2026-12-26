"""Rich (and plain-text) renderers for toast notifications.

``RichToastRenderer`` is the non-Textual fallback surface used by
non-interactive CLI commands and by the Textual widget for individual toast
bodies.  If Rich is unavailable the renderer degrades to
``PlainToastRenderer`` output instead of raising.
"""

from __future__ import annotations

import textwrap
import time
from typing import Any, Iterable, Mapping, Sequence

from .animation import AnimationTrack
from .history import HistoryRecord
from .models import Toast, ToastPhase, ToastProgress
from .severity import Severity
from .theme import (
    SeverityStyle,
    ToastTokenResolver,
    ascii_mode_enabled,
    get_token_resolver,
)

try:  # Rich is the declared CLI dependency, but keep plain fallback importable.
    from rich.console import Console, Group
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover - exercised only without Rich
    Console = None  # type: ignore[assignment]
    Group = None  # type: ignore[assignment]
    Panel = None  # type: ignore[assignment]
    Table = None  # type: ignore[assignment]
    Text = None  # type: ignore[assignment]
    RICH_AVAILABLE = False


def _ascii_enabled(explicit: bool | None = None) -> bool:
    return ascii_mode_enabled(explicit)


def format_progress_bar(
    progress: ToastProgress,
    *,
    width: int = 20,
    ascii_only: bool = False,
    now: float | None = None,
) -> str:
    """Render a compact text progress bar (determinate or indeterminate)."""

    width = max(4, int(width))
    if progress.value is None:
        frame = int((time.monotonic() if now is None else now) * 3.0) % 4
        dots = "." * frame
        if ascii_only:
            return f"[{' ' * 3}working{dots:<3}]"
        return f"[{'…' * 3}working{dots:<3}]"
    filled = int(round(progress.value * width))
    filled = max(0, min(width, filled))
    if ascii_only:
        full_char, empty_char = "#", "-"
    else:
        full_char, empty_char = "█", "░"
    bar = full_char * filled + empty_char * (width - filled)
    percent = int(round(progress.value * 100))
    return f"[{bar}] {percent:3d}%"


def format_remaining(toast: Toast) -> str:
    """Human description of a toast's dismiss timer."""

    if toast.persistent:
        return "pinned"
    if toast.timeout is None:
        return "sticky"
    if toast.remaining is None:
        return f"{toast.timeout:.0f}s"
    seconds = max(0.0, float(toast.remaining))
    if toast.paused:
        return f"paused at {seconds:.1f}s"
    if seconds >= 10:
        return f"{seconds:.0f}s left"
    return f"{seconds:.1f}s left"


def action_label(action: Any, *, ascii_only: bool = False) -> str:
    """Display text for an action button, including shortcut if present."""

    shortcut = getattr(action, "shortcut", None)
    if shortcut:
        return f"[{shortcut}] {action.label}"
    return action.label


class PlainToastRenderer:
    """Width-aware plain text renderer used when Rich is not desired."""

    def __init__(
        self,
        resolver: ToastTokenResolver | None = None,
        *,
        ascii_glyphs: bool | None = None,
        width: int = 80,
        show_meta: bool = True,
    ) -> None:
        self.resolver = resolver or get_token_resolver()
        self.ascii_glyphs = ascii_glyphs
        self.width = max(20, int(width))
        self.show_meta = show_meta

    def render_toast(
        self,
        toast: Toast,
        *,
        animation: AnimationTrack | None = None,
        width: int | None = None,
        compact: bool = False,
    ) -> str:
        ascii_only = _ascii_enabled(self.ascii_glyphs)
        style = self.resolver.style(toast.severity, ascii_only=ascii_only)
        width = self.width if width is None else max(20, int(width))
        indent = ""
        if animation is not None and animation.phase == ToastPhase.ENTERING:
            indent = " " * max(0, int(animation.offset_x))
        count_suffix = f" x{toast.count}" if toast.count > 1 else ""
        lines: list[str] = [
            f"{indent}{style.glyph} [{style.label}] {toast.title}{count_suffix}"
        ]
        body_width = max(10, width - 2 - len(indent))
        if toast.message:
            for paragraph in toast.message.splitlines() or [""]:
                wrapped = textwrap.wrap(paragraph, width=body_width) or [""]
                for line in wrapped:
                    lines.append(f"{indent}  {line}")
        if toast.progress is not None:
            bar = format_progress_bar(
                toast.progress, width=min(24, max(8, body_width - 16)), ascii_only=ascii_only
            )
            label = f" {toast.progress.label}" if toast.progress.label else ""
            lines.append(f"{indent}  {bar}{label}")
        if toast.actions and not compact:
            parts = []
            for action in toast.actions:
                text = action_label(action, ascii_only=ascii_only)
                if action.primary:
                    text = f"*{text}*"
                if action.disabled:
                    text = f"({text})"
                parts.append(text)
            lines.append(f"{indent}  " + "  ".join(parts))
        if self.show_meta and not compact:
            meta_bits = [format_remaining(toast)]
            if toast.dedup_key:
                meta_bits.append(f"id:{toast.id}")
            if toast.source:
                meta_bits.append(toast.source)
            lines.append(f"{indent}  ({' · '.join(meta_bits)})")
        return "\n".join(lines)

    def render_stack(
        self,
        toasts: Sequence[Toast],
        *,
        animations: Mapping[str, AnimationTrack] | None = None,
        width: int | None = None,
        compact: bool = False,
    ) -> str:
        blocks: list[str] = []
        for toast in toasts:
            animation = animations.get(toast.id) if animations else None
            blocks.append(
                self.render_toast(
                    toast, animation=animation, width=width, compact=compact
                )
            )
        return "\n".join(blocks)

    def render_record(self, record: HistoryRecord) -> str:
        ascii_only = _ascii_enabled(self.ascii_glyphs)
        style = self.resolver.style(record.severity, ascii_only=ascii_only)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.updated_at or record.created_at))
        count = f" x{record.count}" if record.count > 1 else ""
        message = f" — {record.message}" if record.message else ""
        status = record.lifecycle
        if record.dismiss_reason and record.lifecycle != "active":
            status = f"{record.lifecycle} ({record.dismiss_reason})"
        pin = " [pinned]" if record.persistent else ""
        return (
            f"{stamp} {style.glyph} [{style.label}]{count} {record.title}"
            f"{message} ({status}){pin}"
        )

    def render_history(
        self,
        records: Sequence[HistoryRecord],
        *,
        limit: int | None = None,
    ) -> str:
        items = list(records)
        if limit is not None:
            items = items[: max(0, limit)]
        return "\n".join(self.render_record(record) for record in items)


class RichToastRenderer:
    """Rich renderables for toasts, stacks and notification history."""

    def __init__(
        self,
        console: Any = None,
        *,
        resolver: ToastTokenResolver | None = None,
        ascii_glyphs: bool | None = None,
        width: int | None = None,
        show_meta: bool = True,
        plain_width: int = 80,
    ) -> None:
        self.console = console
        self.resolver = resolver or get_token_resolver()
        self.ascii_glyphs = ascii_glyphs
        self.width = width
        self.show_meta = show_meta
        self.plain = PlainToastRenderer(
            self.resolver,
            ascii_glyphs=ascii_glyphs,
            width=plain_width,
            show_meta=show_meta,
        )

    def _style(self, severity: Severity | str) -> SeverityStyle:
        return self.resolver.style(
            severity, ascii_only=_ascii_enabled(self.ascii_glyphs)
        )

    def _action_line(self, toast: Toast, style: SeverityStyle) -> Any:
        if not toast.actions:
            return None
        ascii_only = _ascii_enabled(self.ascii_glyphs)
        line = Text()
        for index, action in enumerate(toast.actions):
            if index:
                line.append("  ")
            label = action_label(action, ascii_only=ascii_only)
            action_style = "bold" if action.primary else ""
            if action.disabled:
                action_style = "dim"
            line.append(label, style=action_style)
        return line

    def render_toast(
        self,
        toast: Toast,
        *,
        animation: AnimationTrack | None = None,
        width: int | None = None,
        compact: bool = False,
    ) -> Any:
        if not RICH_AVAILABLE:
            return self.plain.render_toast(
                toast,
                animation=animation,
                width=width or self.width,
                compact=compact,
            )

        style = self._style(toast.severity)
        ascii_only = _ascii_enabled(self.ascii_glyphs)
        title_parts = [style.glyph, " ", toast.title]
        if toast.count > 1:
            title_parts.append(f" x{toast.count}")
        title = Text("".join(title_parts), style=f"bold {style.color}")

        body = Text()
        first = True
        if toast.message:
            body.append(toast.message, style=style.color)
            first = False
        if toast.progress is not None:
            if not first:
                body.append("\n")
            bar = format_progress_bar(
                toast.progress,
                width=min(24, max(8, (width or self.width or 60) - 24)),
                ascii_only=ascii_only,
            )
            body.append(bar, style=style.color)
            if toast.progress.label:
                body.append(f"  {toast.progress.label}")
            first = False
        if toast.actions and not compact:
            if not first:
                body.append("\n")
            action_line = self._action_line(toast, style)
            if action_line is not None:
                body.append_text(action_line)
            first = False
        if self.show_meta and not compact:
            if not first:
                body.append("\n")
            meta = format_remaining(toast)
            if toast.source:
                meta = f"{meta} · {toast.source}"
            body.append(meta, style="dim")
        if first:
            body.append(" ", style="dim")

        left_pad = 1
        if animation is not None and animation.phase == ToastPhase.ENTERING:
            left_pad += max(0, int(animation.offset_x))
        panel_kwargs: dict[str, Any] = {
            "title": title,
            "title_align": "left",
            "border_style": style.border,
            "style": f"on {style.background}",
            "padding": (0, 1, 0, left_pad),
            "expand": True,
        }
        resolved_width = width if width is not None else self.width
        if resolved_width is not None:
            panel_kwargs["width"] = int(resolved_width)
        return Panel(body, **panel_kwargs)

    def render_stack(
        self,
        toasts: Sequence[Toast],
        *,
        animations: Mapping[str, AnimationTrack] | None = None,
        width: int | None = None,
        compact: bool = False,
    ) -> Any:
        if not RICH_AVAILABLE:
            return self.plain.render_stack(
                toasts, animations=animations, width=width, compact=compact
            )
        renderables: list[Any] = []
        for toast in toasts:
            animation = (
                animations.get(toast.id)
                if animations is not None
                else None
            )
            renderables.append(
                self.render_toast(
                    toast, animation=animation, width=width, compact=compact
                )
            )
        return Group(*renderables)

    def render_history(
        self,
        records: Iterable[HistoryRecord],
        *,
        title: str = "Notification History",
        limit: int | None = None,
        show_dismissed: bool = True,
    ) -> Any:
        items = list(records)
        if limit is not None:
            items = items[: max(0, limit)]
        if not show_dismissed:
            items = [rec for rec in items if rec.lifecycle == "active"]
        if not RICH_AVAILABLE:
            header = f"{title}\n" if title else ""
            return header + self.plain.render_history(items)
        table = Table(title=title, show_lines=False, expand=True)
        table.add_column("Time", style="dim", no_wrap=True)
        table.add_column("Level", no_wrap=True)
        table.add_column("Title", style="bold")
        table.add_column("Message")
        table.add_column("Status", style="dim")
        for record in items:
            style = self._style(record.severity)
            stamp = time.strftime(
                "%H:%M:%S",
                time.localtime(record.updated_at or record.created_at),
            )
            status_bits = [record.lifecycle]
            if record.dismiss_reason and record.lifecycle != "active":
                status_bits.append(record.dismiss_reason)
            if record.persistent:
                status_bits.append("pinned")
            if record.count > 1:
                status_bits.append(f"x{record.count}")
            table.add_row(
                stamp,
                Text(f"{style.glyph} {style.label}", style=style.color),
                f"{record.title}",
                record.message or "",
                " ".join(status_bits),
            )
        return table

    def _resolve_console(self, console: Any = None) -> Any:
        if console is not None:
            return console
        if self.console is not None:
            return self.console
        if Console is None:
            raise RuntimeError("rich is not installed")
        return Console()

    def print_toast(self, toast: Toast, *, console: Any = None, **kwargs: Any) -> None:
        target = self._resolve_console(console)
        target.print(self.render_toast(toast, **kwargs))

    def print_stack(
        self,
        toasts: Sequence[Toast],
        *,
        console: Any = None,
        **kwargs: Any,
    ) -> None:
        target = self._resolve_console(console)
        target.print(self.render_stack(toasts, **kwargs))

    def print_history(
        self,
        records: Iterable[HistoryRecord],
        *,
        console: Any = None,
        **kwargs: Any,
    ) -> None:
        target = self._resolve_console(console)
        target.print(self.render_history(records, **kwargs))


def render_notification(
    title: str,
    message: str = "",
    *,
    severity: Severity | str = Severity.INFO,
    toast: Toast | None = None,
    renderer: Any = None,
    plain: bool = False,
    console: Any = None,
    **toast_kwargs: Any,
) -> Any:
    """Render a one-off notification without a manager.

    Useful for simple CLI commands::

        console.print(render_notification("Saved", "model.qbin", severity="success"))
    """

    from .models import Toast as ToastModel

    item = toast or ToastModel(
        title=title,
        message=message,
        severity=Severity.coerce(severity),
        **toast_kwargs,
    )
    if plain:
        renderer = renderer or PlainToastRenderer()
        return renderer.render_toast(item)
    renderer = renderer or RichToastRenderer(console=console)
    renderable = renderer.render_toast(item)
    if console is not None:
        console.print(renderable)
        return renderable
    return renderable


__all__ = [
    "PlainToastRenderer",
    "RICH_AVAILABLE",
    "RichToastRenderer",
    "action_label",
    "format_progress_bar",
    "format_remaining",
    "render_notification",
]
