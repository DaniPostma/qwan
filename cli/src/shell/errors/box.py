"""Rich rendering for structured QWAN errors.

The renderer has no hard dependency on a specific palette: callers may pass an
:class:`ErrorTheme` derived from the design system.  The defaults use Rich's
standard named styles so text remains legible in ordinary terminals.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Optional, Sequence, Union

from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.text import Text

from .models import QwanError, Severity, SourceSpan
from .source import SnippetView, snippet_from_file, snippet_from_source
from .stack import (
    CollapsedStack,
    Frame,
    StackFold,
    StackTraceData,
    collapse_frames,
    frames_from_traceback,
)


@dataclass(frozen=True)
class ErrorTheme:
    """Semantic style names consumed by the error box."""

    border_error: str = "red"
    border_warning: str = "yellow"
    border_info: str = "cyan"
    border_critical: str = "bold red"
    title: str = "bold"
    code: str = "bold"
    message: str = "bold"
    location: str = "dim"
    section_label: str = "bold"
    source_line: str = ""
    source_context: str = "dim"
    source_marker: str = "bold"
    caret: str = "bold red"
    caret_warning: str = "bold yellow"
    caret_info: str = "bold cyan"
    context_key: str = "bold"
    context_value: str = ""
    cause: str = "yellow"
    hint: str = "green"
    command: str = "bold green"
    docs: str = "blue underline"
    stack_header: str = "bold"
    stack_frame: str = "dim"
    stack_source: str = "italic"
    stack_fold: str = "dim italic"

    def border_for(self, severity: Severity) -> str:
        return {
            Severity.INFO: self.border_info,
            Severity.WARNING: self.border_warning,
            Severity.ERROR: self.border_error,
            Severity.CRITICAL: self.border_critical,
        }.get(severity, self.border_error)

    def caret_for(self, severity: Severity) -> str:
        return {
            Severity.INFO: self.caret_info,
            Severity.WARNING: self.caret_warning,
            Severity.ERROR: self.caret,
            Severity.CRITICAL: self.caret,
        }.get(severity, self.caret)


DEFAULT_THEME = ErrorTheme()


def _format_value(value: Any, limit: int = 200) -> str:
    if isinstance(value, str):
        rendered = value
    elif isinstance(value, (int, float, bool)) or value is None:
        rendered = repr(value)
    else:
        try:
            rendered = repr(value)
        except Exception:
            rendered = f"<{type(value).__name__}>"
    rendered = rendered.replace("\n", "\\n")
    if len(rendered) > limit:
        rendered = rendered[: max(0, limit - 1)] + "…"
    return rendered


def _append_source(text: Text, snippet: SnippetView, theme: ErrorTheme, severity: Severity) -> None:
    num_width = max(
        snippet.line_number_width,
        len(str(max((row.number for row in snippet.rows), default=snippet.line))),
    )
    caret_width = max(1, snippet.width)
    for row in snippet.rows:
        marker = ">" if row.target else " "
        if row.target:
            text.append(f"{marker} ", style=theme.source_marker)
            text.append(f"{row.number:>{num_width}}", style=theme.source_marker)
            text.append(" | ", style=theme.source_context)
            text.append(row.text, style=theme.source_line)
        else:
            text.append(f"{marker} ", style=theme.source_context)
            text.append(f"{row.number:>{num_width}}", style=theme.source_context)
            text.append(" | ", style=theme.source_context)
            text.append(row.text, style=theme.source_context)
        text.append("\n")
        if row.target:
            gutter = " " * (num_width + 3)
            text.append(f"{gutter}| ", style=theme.source_context)
            text.append(" " * max(0, snippet.caret_prefix), style="")
            text.append("^" * caret_width, style=theme.caret_for(severity))
            if snippet.label:
                text.append(f" {snippet.label}", style=theme.caret_for(severity))
            text.append("\n")


def _normalize_stack_lines(
    stack: Any,
    *,
    max_frames: int,
    hide_library: bool,
    hide_internal: bool,
) -> list[str]:
    if stack is None:
        return []
    if isinstance(stack, StackTraceData):
        return stack.render_plain(
            max_frames=max_frames,
            hide_library=hide_library,
            hide_internal=hide_internal,
        ).splitlines()
    if isinstance(stack, CollapsedStack):
        return stack.render_lines()
    if isinstance(stack, TracebackType):
        frames = frames_from_traceback(stack, include_internal=not hide_internal)
        return collapse_frames(
            frames,
            max_frames=max_frames,
            hide_library=hide_library,
            hide_internal=hide_internal,
        ).render_lines()
    if isinstance(stack, (list, tuple)):
        frames = [f for f in stack if isinstance(f, Frame)]
        return collapse_frames(
            frames,
            max_frames=max_frames,
            hide_library=hide_library,
            hide_internal=hide_internal,
        ).render_lines()
    return []


def build_error_box(
    error: QwanError,
    *,
    theme: Optional[ErrorTheme] = None,
    snippet: Optional[SnippetView] = None,
    source_text: Optional[str] = None,
    stack: Any = None,
    max_frames: int = 10,
    hide_library: bool = True,
    hide_internal: bool = False,
    load_source: bool = True,
    show_context: bool = True,
    show_causes: bool = True,
    show_hints: bool = True,
    show_docs: bool = True,
    show_markers: bool = True,
) -> RenderableType:
    """Build a Rich renderable for *error*."""
    theme = theme or DEFAULT_THEME
    severity = error.severity or Severity.ERROR
    if snippet is None and error.source is not None:
        if source_text is not None:
            snippet = snippet_from_source(source_text, error.source)
        elif load_source and error.source.path:
            snippet = snippet_from_file(error.source.path, error.source)
    if snippet is None and source_text is not None and error.source is not None:
        snippet = snippet_from_source(source_text, error.source)

    body = Text()
    if error.source is not None:
        location = f"{error.source.path or '<input>'}:{error.source.line}:{error.source.column}"
        body.append("at ", style=theme.location)
        body.append(location, style=theme.location)
        body.append("\n\n")

    if show_markers:
        body.append("× " if severity.is_error else "! ", style=theme.caret_for(severity))
    body.append(error.message, style=theme.message)
    body.append("\n")

    if snippet is not None:
        body.append("\n")
        _append_source(body, snippet, theme, severity)

    if show_context and error.context:
        body.append("\n")
        body.append("Context", style=theme.section_label)
        body.append("\n")
        for key in sorted(error.context):
            value = error.context[key]
            body.append("  ")
            body.append(str(key), style=theme.context_key)
            body.append(" = ", style=theme.context_key)
            body.append(_format_value(value), style=theme.context_value)
            body.append("\n")

    if show_causes and error.causes:
        body.append("\n")
        body.append("Caused by", style=theme.section_label)
        body.append("\n")
        for cause in error.causes:
            body.append("  • ", style=theme.cause)
            body.append(cause.message, style=theme.cause)
            if cause.source is not None:
                where = f"{cause.source.path or '<input>'}:{cause.source.line}:{cause.source.column}"
                body.append(f" [{where}]", style=theme.location)
            body.append("\n")

    if show_hints and error.fix_hints:
        body.append("\n")
        body.append("How to fix", style=theme.section_label)
        body.append("\n")
        for hint in error.fix_hints:
            body.append("  → ", style=theme.hint)
            body.append(hint.message, style=theme.hint)
            if hint.command:
                body.append("  ")
                body.append(hint.command, style=theme.command)
            body.append("\n")

    stack_lines = _normalize_stack_lines(
        stack,
        max_frames=max_frames,
        hide_library=hide_library,
        hide_internal=hide_internal,
    )
    if stack_lines:
        body.append("\n")
        body.append("Stack trace", style=theme.stack_header)
        body.append("\n")
        for line in stack_lines:
            stripped = line.strip()
            if stripped.startswith("... "):
                body.append(f"{line}\n", style=theme.stack_fold)
            elif stripped.startswith("at "):
                body.append(line, style=theme.stack_frame)
                if "  [" in line:
                    # Highlight the inline source excerpt when present.
                    pass
                body.append("\n")
            elif stripped.startswith("During handling"):
                body.append(f"{line}\n", style=theme.stack_header)
            else:
                body.append(f"{line}\n", style=theme.stack_source)

    if show_docs:
        url = error.docs_url
        if url:
            body.append("\n")
            body.append("Docs: ", style=theme.location)
            body.append(url, style=theme.docs)
            body.append("\n")

    title = Text()
    title.append(f" {severity.value.upper()} ", style=theme.title)
    title.append(f"[{error.code}]", style=theme.code)
    info_title = error.title
    if info_title and info_title != error.code:
        title.append(f"  {info_title}", style=theme.title)

    panel = Panel(
        body,
        title=title,
        title_align="left",
        border_style=theme.border_for(severity),
        padding=(0, 1),
        expand=True,
    )
    return panel


def build_error_group(
    errors: Sequence[QwanError],
    *,
    theme: Optional[ErrorTheme] = None,
    **kwargs: Any,
) -> Group:
    renderables = [build_error_box(error, theme=theme, **kwargs) for error in errors]
    return Group(*renderables)


def render_error_box_to_str(
    error: QwanError,
    *,
    width: int = 100,
    color: bool = False,
    theme: Optional[ErrorTheme] = None,
    **kwargs: Any,
) -> str:
    buffer = io.StringIO()
    console = Console(
        file=buffer,
        force_terminal=color,
        color_system="standard" if color else None,
        width=width,
        highlight=False,
        soft_wrap=False,
        legacy_windows=False,
    )
    console.print(build_error_box(error, theme=theme, **kwargs))
    return buffer.getvalue()


def print_error_box(
    error: QwanError,
    *,
    console: Optional[Console] = None,
    theme: Optional[ErrorTheme] = None,
    **kwargs: Any,
) -> None:
    target = console or Console(stderr=True, highlight=False)
    target.print(build_error_box(error, theme=theme, **kwargs))


__all__ = [
    "ErrorTheme",
    "DEFAULT_THEME",
    "build_error_box",
    "build_error_group",
    "render_error_box_to_str",
    "print_error_box",
]
