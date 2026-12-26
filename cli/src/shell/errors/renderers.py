"""JSON, plain-text and Rich human renderers for errors and diagnostics."""

from __future__ import annotations

import io
import json
from types import TracebackType
from typing import Any, Iterable, Optional, Sequence, TextIO, Union

from rich.console import Console

from .box import DEFAULT_THEME, ErrorTheme, build_error_box, build_error_group
from .models import QwanError, Severity
from .source import SnippetView, snippet_from_file, snippet_from_source
from .stack import (
    CollapsedStack,
    Frame,
    StackTraceData,
    collapse_frames,
    frames_from_traceback,
)


ErrorLike = Union[QwanError, BaseException]


def _coerce_error(error: ErrorLike) -> QwanError:
    if isinstance(error, QwanError):
        return error
    return QwanError.from_exception(error)


def _resolve_snippet(
    error: QwanError,
    *,
    snippet: Optional[SnippetView] = None,
    source_text: Optional[str] = None,
    load_source: bool = True,
) -> Optional[SnippetView]:
    if snippet is not None:
        return snippet
    if error.source is None:
        return None
    if source_text is not None:
        return snippet_from_source(source_text, error.source)
    if load_source and error.source.path:
        return snippet_from_file(error.source.path, error.source)
    return None


def _stack_plain(
    stack: Any,
    *,
    max_frames: int = 10,
    hide_library: bool = True,
    hide_internal: bool = False,
) -> str:
    if stack is None:
        return ""
    if isinstance(stack, StackTraceData):
        return stack.render_plain(
            max_frames=max_frames,
            hide_library=hide_library,
            hide_internal=hide_internal,
        )
    if isinstance(stack, CollapsedStack):
        return "\n".join(stack.render_lines())
    if isinstance(stack, TracebackType):
        frames = frames_from_traceback(stack, include_internal=not hide_internal)
        collapsed = collapse_frames(
            frames,
            max_frames=max_frames,
            hide_library=hide_library,
            hide_internal=hide_internal,
        )
        return "\n".join(collapsed.render_lines())
    if isinstance(stack, (list, tuple)):
        frames = [frame for frame in stack if isinstance(frame, Frame)]
        collapsed = collapse_frames(
            frames,
            max_frames=max_frames,
            hide_library=hide_library,
            hide_internal=hide_internal,
        )
        return "\n".join(collapsed.render_lines())
    return ""


class PlainRenderer:
    """Terminal-independent diagnostic format.

    With no source location the first line is ``severity[CODE]: message``;
    with a location it follows the compiler convention
    ``file:line:column: severity[CODE]: message``.
    """

    def __init__(
        self,
        *,
        show_source: bool = True,
        show_stack: bool = True,
        show_docs: bool = True,
        show_hints: bool = True,
        show_context: bool = False,
        max_frames: int = 10,
        hide_library: bool = True,
        hide_internal: bool = False,
        load_source: bool = True,
    ) -> None:
        self.show_source = show_source
        self.show_stack = show_stack
        self.show_docs = show_docs
        self.show_hints = show_hints
        self.show_context = show_context
        self.max_frames = max_frames
        self.hide_library = hide_library
        self.hide_internal = hide_internal
        self.load_source = load_source

    def render(
        self,
        error: ErrorLike,
        *,
        source_text: Optional[str] = None,
        snippet: Optional[SnippetView] = None,
        stack: Any = None,
    ) -> str:
        err = _coerce_error(error)
        severity = err.severity or Severity.ERROR
        lines: list[str] = []
        if err.source is not None:
            where = f"{err.source.path or '<input>'}:{err.source.line}:{err.source.column}"
            lines.append(f"{where}: {severity.value}[{err.code}]: {err.message}")
        else:
            lines.append(f"{severity.value}[{err.code}]: {err.message}")

        if self.show_source:
            resolved = _resolve_snippet(
                err,
                snippet=snippet,
                source_text=source_text,
                load_source=self.load_source,
            )
            if resolved is not None:
                snippet_text = resolved.render_plain(show_path=False)
                for snippet_line in snippet_text.splitlines():
                    lines.append(f"  {snippet_line}")

        for cause in err.causes:
            suffix = ""
            if cause.source is not None:
                suffix = f" [{cause.source.path or '<input>'}:{cause.source.line}:{cause.source.column}]"
            prefix = f"note[{cause.code}]" if cause.code else "note"
            lines.append(f"  {prefix}: {cause.message}{suffix}")

        if self.show_context and err.context:
            for key in sorted(err.context):
                value = err.context[key]
                lines.append(f"  context: {key} = {value!r}")

        if self.show_hints:
            for hint in err.fix_hints:
                text = hint.message
                if hint.command:
                    text = f"{text} (`{hint.command}`)"
                lines.append(f"  hint: {text}")

        if self.show_docs:
            url = err.docs_url
            if url:
                lines.append(f"  docs: {url}")

        if self.show_stack and stack is not None:
            stack_text = _stack_plain(
                stack,
                max_frames=self.max_frames,
                hide_library=self.hide_library,
                hide_internal=self.hide_internal,
            )
            if stack_text:
                for stack_line in stack_text.splitlines():
                    lines.append(f"  {stack_line}")

        return "\n".join(lines)

    def render_many(
        self,
        errors: Iterable[ErrorLike],
        *,
        summary: bool = True,
        quiet: bool = False,
        source_text: Optional[str] = None,
    ) -> str:
        rendered: list[str] = []
        error_count = 0
        warning_count = 0
        for item in errors:
            err = _coerce_error(item)
            rendered.append(self.render(err, source_text=source_text))
            if err.severity is not None and err.severity.is_error:
                error_count += 1
            elif err.severity == Severity.WARNING:
                warning_count += 1
        text = "\n".join(rendered)
        if summary and not quiet and (error_count or warning_count):
            summary_line = f"{error_count} error(s), {warning_count} warning(s)"
            text = f"{text}\n{summary_line}" if text else summary_line
        return text

    def print(
        self,
        error: ErrorLike,
        *,
        stream: Optional[TextIO] = None,
        source_text: Optional[str] = None,
        snippet: Optional[SnippetView] = None,
        stack: Any = None,
    ) -> None:
        import sys

        target = stream or sys.stderr
        target.write(self.render(error, source_text=source_text, snippet=snippet, stack=stack) + "\n")


class JsonRenderer:
    """Structured JSON / JSONL output.

    ``diagnostic=True`` emits the compiler diagnostic shape documented in
    ``docs/spec/model-spec-language.md`` (``severity``, ``code``, ``file``,
    ``line``, ``column``, ``message``, ``notes``).  The default emits the full
    :class:`QwanError` structure including context and remediation hints.
    """

    def __init__(
        self,
        *,
        indent: Optional[int] = None,
        diagnostic: bool = False,
        redactor: Any = None,
        ensure_ascii: bool = False,
    ) -> None:
        self.indent = indent
        self.diagnostic = diagnostic
        self.redactor = redactor
        self.ensure_ascii = ensure_ascii

    def _redact(self, data: Any) -> Any:
        if self.redactor is not None:
            return self.redactor.redact(data)
        return data

    def to_dict(self, error: ErrorLike) -> dict[str, Any]:
        err = _coerce_error(error)
        if self.diagnostic:
            data: dict[str, Any] = {
                "severity": (err.severity or Severity.ERROR).value,
                "code": err.code,
                "file": err.source.path if err.source and err.source.path is not None else "<input>",
                "line": err.source.line if err.source else 1,
                "column": err.source.column if err.source else 1,
                "message": err.message,
            }
            if err.source is not None:
                if err.source.end_line is not None:
                    data["end_line"] = err.source.end_line
                if err.source.end_column is not None:
                    data["end_column"] = err.source.end_column
            notes: list[dict[str, Any]] = []
            for cause in err.causes:
                note: dict[str, Any] = {"message": cause.message}
                if cause.source is not None:
                    note["file"] = cause.source.path
                    note["line"] = cause.source.line
                    note["column"] = cause.source.column
                notes.append(note)
            for hint in err.fix_hints:
                notes.append({"message": hint.message})
            if notes:
                data["notes"] = notes
            return self._redact(data)
        return self._redact(err.to_dict())

    def render(
        self,
        error: ErrorLike,
        *,
        source_text: Optional[str] = None,
        snippet: Optional[SnippetView] = None,
        stack: Any = None,
    ) -> str:
        data = self.to_dict(error)
        if not self.diagnostic and stack is not None:
            stack_text = _stack_plain(stack)
            if stack_text:
                data = dict(data)
                data["stack"] = stack_text.splitlines()
        if self.indent is not None:
            return json.dumps(data, indent=self.indent, ensure_ascii=self.ensure_ascii, default=str)
        return json.dumps(data, ensure_ascii=self.ensure_ascii, separators=(",", ":"), default=str)

    def render_many_jsonl(self, errors: Iterable[ErrorLike]) -> str:
        lines = [self.render(item) for item in errors]
        return "\n".join(lines)

    def render_many(self, errors: Iterable[ErrorLike]) -> str:
        return self.render_many_jsonl(errors)

    def print(
        self,
        error: ErrorLike,
        *,
        stream: Optional[TextIO] = None,
        source_text: Optional[str] = None,
        snippet: Optional[SnippetView] = None,
        stack: Any = None,
    ) -> None:
        import sys

        target = stream or sys.stderr
        target.write(self.render(error, source_text=source_text, snippet=snippet, stack=stack) + "\n")


class HumanRenderer:
    """Rich boxed renderer with optional colour for terminals."""

    def __init__(
        self,
        *,
        console: Optional[Console] = None,
        theme: Optional[ErrorTheme] = None,
        show_source: bool = True,
        show_stack: bool = True,
        max_frames: int = 10,
        hide_library: bool = True,
        hide_internal: bool = False,
        load_source: bool = True,
        width: Optional[int] = None,
        color: Optional[bool] = None,
    ) -> None:
        self.console = console
        self.theme = theme or DEFAULT_THEME
        self.show_source = show_source
        self.show_stack = show_stack
        self.max_frames = max_frames
        self.hide_library = hide_library
        self.hide_internal = hide_internal
        self.load_source = load_source
        self.width = width
        self.color = color

    def _box_kwargs(
        self,
        *,
        source_text: Optional[str],
        snippet: Optional[SnippetView],
        stack: Any,
    ) -> dict[str, Any]:
        return {
            "theme": self.theme,
            "snippet": snippet if self.show_source else None,
            "source_text": source_text if self.show_source else None,
            "stack": stack if self.show_stack else None,
            "max_frames": self.max_frames,
            "hide_library": self.hide_library,
            "hide_internal": self.hide_internal,
            "load_source": self.load_source and self.show_source,
        }

    def render(
        self,
        error: ErrorLike,
        *,
        source_text: Optional[str] = None,
        snippet: Optional[SnippetView] = None,
        stack: Any = None,
    ) -> str:
        err = _coerce_error(error)
        buffer = io.StringIO()
        use_color = bool(self.color) if self.color is not None else False
        console = Console(
            file=buffer,
            force_terminal=use_color,
            color_system="standard" if use_color else None,
            width=self.width or 100,
            highlight=False,
            soft_wrap=False,
            legacy_windows=False,
        )
        console.print(build_error_box(err, **self._box_kwargs(source_text=source_text, snippet=snippet, stack=stack)))
        return buffer.getvalue().rstrip("\n")

    def render_many(
        self,
        errors: Iterable[ErrorLike],
        *,
        source_text: Optional[str] = None,
        stack: Any = None,
        summary: bool = False,
    ) -> str:
        chunks: list[str] = []
        error_count = 0
        warning_count = 0
        for item in errors:
            err = _coerce_error(item)
            chunks.append(self.render(err, source_text=source_text, stack=stack))
            if err.severity is not None and err.severity.is_error:
                error_count += 1
            elif err.severity == Severity.WARNING:
                warning_count += 1
        text = "\n\n".join(chunks)
        if summary and (error_count or warning_count):
            summary_line = f"{error_count} error(s), {warning_count} warning(s)"
            text = f"{text}\n{summary_line}" if text else summary_line
        return text

    def print(
        self,
        error: ErrorLike,
        *,
        console: Optional[Console] = None,
        source_text: Optional[str] = None,
        snippet: Optional[SnippetView] = None,
        stack: Any = None,
    ) -> None:
        err = _coerce_error(error)
        target = console or self.console or Console(stderr=True, highlight=False)
        target.print(build_error_box(err, **self._box_kwargs(source_text=source_text, snippet=snippet, stack=stack)))

    def print_many(
        self,
        errors: Iterable[ErrorLike],
        *,
        console: Optional[Console] = None,
        source_text: Optional[str] = None,
        stack: Any = None,
    ) -> None:
        target = console or self.console or Console(stderr=True, highlight=False)
        items = [_coerce_error(item) for item in errors]
        renderables = [
            build_error_box(err, **self._box_kwargs(source_text=source_text, snippet=None, stack=stack))
            for err in items
        ]
        if renderables:
            from rich.console import Group

            target.print(Group(*renderables), sep="")


_FORMAT_ALIASES = {
    "human": "human",
    "rich": "human",
    "box": "human",
    "plain": "plain",
    "text": "plain",
    "json": "json",
}


def normalize_format(fmt: str) -> str:
    key = str(fmt or "human").strip().lower()
    if key not in _FORMAT_ALIASES:
        raise ValueError(f"unknown diagnostic format: {fmt!r} (expected human, plain or json)")
    return _FORMAT_ALIASES[key]


def make_renderer(
    fmt: str = "human",
    *,
    console: Optional[Console] = None,
    theme: Optional[ErrorTheme] = None,
    color: Optional[bool] = None,
    redactor: Any = None,
    diagnostic_json: bool = False,
    max_frames: int = 10,
    show_stack: bool = True,
    show_source: bool = True,
    load_source: bool = True,
    width: Optional[int] = None,
) -> Union[HumanRenderer, PlainRenderer, JsonRenderer]:
    kind = normalize_format(fmt)
    if kind == "human":
        return HumanRenderer(
            console=console,
            theme=theme,
            show_stack=show_stack,
            show_source=show_source,
            load_source=load_source,
            max_frames=max_frames,
            width=width,
            color=color,
        )
    if kind == "plain":
        return PlainRenderer(
            show_stack=show_stack,
            show_source=show_source,
            load_source=load_source,
            max_frames=max_frames,
        )
    return JsonRenderer(redactor=redactor, diagnostic=diagnostic_json)


def render_error(
    error: ErrorLike,
    *,
    format: str = "human",
    console: Optional[Console] = None,
    theme: Optional[ErrorTheme] = None,
    color: Optional[bool] = None,
    source_text: Optional[str] = None,
    snippet: Optional[SnippetView] = None,
    stack: Any = None,
    max_frames: int = 10,
    show_stack: bool = True,
    show_source: bool = True,
    load_source: bool = True,
    redactor: Any = None,
    diagnostic_json: bool = False,
    width: Optional[int] = None,
) -> str:
    """Render a single error in the requested format and return the text."""
    renderer = make_renderer(
        format,
        console=console,
        theme=theme,
        color=color,
        redactor=redactor,
        diagnostic_json=diagnostic_json,
        max_frames=max_frames,
        show_stack=show_stack,
        show_source=show_source,
        load_source=load_source,
        width=width,
    )
    if isinstance(renderer, JsonRenderer):
        return renderer.render(error, stack=stack if show_stack else None)
    return renderer.render(error, source_text=source_text, snippet=snippet, stack=stack)


def render_diagnostics(
    errors: Iterable[ErrorLike],
    *,
    format: str = "plain",
    console: Optional[Console] = None,
    theme: Optional[ErrorTheme] = None,
    color: Optional[bool] = None,
    source_text: Optional[str] = None,
    summary: bool = True,
    quiet: bool = False,
    stack: Any = None,
    max_frames: int = 10,
    redactor: Any = None,
    diagnostic_json: bool = False,
    width: Optional[int] = None,
) -> str:
    """Render a collection of diagnostics."""
    items = list(errors)
    kind = normalize_format(format)
    renderer = make_renderer(
        kind,
        console=console,
        theme=theme,
        color=color,
        redactor=redactor,
        diagnostic_json=diagnostic_json,
        max_frames=max_frames,
        width=width,
    )
    if kind == "json":
        assert isinstance(renderer, JsonRenderer)
        return renderer.render_many(items)
    if kind == "plain":
        assert isinstance(renderer, PlainRenderer)
        return renderer.render_many(items, summary=summary, quiet=quiet, source_text=source_text)
    assert isinstance(renderer, HumanRenderer)
    chunks = [renderer.render(item, source_text=source_text, stack=stack) for item in items]
    text = "\n\n".join(chunks)
    if summary and not quiet:
        error_count = 0
        warning_count = 0
        for item in items:
            err = _coerce_error(item)
            if err.severity is not None and err.severity.is_error:
                error_count += 1
            elif err.severity == Severity.WARNING:
                warning_count += 1
        if error_count or warning_count:
            line = f"{error_count} error(s), {warning_count} warning(s)"
            text = f"{text}\n{line}" if text else line
    return text


__all__ = [
    "ErrorLike",
    "PlainRenderer",
    "JsonRenderer",
    "HumanRenderer",
    "normalize_format",
    "make_renderer",
    "render_error",
    "render_diagnostics",
]
