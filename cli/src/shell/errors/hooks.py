"""Exception hooks and context managers integrating the error model."""

from __future__ import annotations

import sys
import threading
import traceback
from types import TracebackType
from typing import Any, Callable, Optional, Sequence, Type

from .models import ErrorCategory, ErrorCause, FixHint, QwanError, Severity, SourceSpan
from .renderers import HumanRenderer, JsonRenderer, PlainRenderer, make_renderer
from .stack import StackTraceData, stacktrace_from_exception


_ORIGINAL_SYSEXCEPTHOOK: Callable[..., Any] = sys.__excepthook__
_ORIGINAL_THREADING_EXCEPTHOOK: Any = getattr(threading, "excepthook", None)
_PREVIOUS_SYSEXCEPTHOOK: Optional[Callable[..., Any]] = None
_PREVIOUS_THREADING_EXCEPTHOOK: Optional[Callable[..., Any]] = None
_INSTALLED_SYSEXCEPTHOOK: Optional[Callable[..., Any]] = None
_INSTALLED_THREADING_EXCEPTHOOK: Optional[Callable[..., Any]] = None


def _resolve_history(history: Any) -> Any:
    if history is not None:
        return history
    try:
        from .diagnostics import GLOBAL_HISTORY

        return GLOBAL_HISTORY
    except Exception:  # pragma: no cover
        return None


def handle_exception(
    exc_type: Optional[Type[BaseException]],
    exc_value: BaseException,
    exc_tb: Optional[TracebackType],
    *,
    console: Any = None,
    renderer: Any = None,
    format: str = "human",
    record: bool = True,
    history: Any = None,
    load_source: bool = True,
    max_frames: int = 10,
    hide_library: bool = True,
    show_stack: bool = True,
    quiet: bool = False,
) -> QwanError:
    """Render and optionally record an uncaught exception.

    Returns the structured error that was displayed.  ``KeyboardInterrupt`` is
    reported briefly without a traceback.
    """
    if exc_value is None:
        exc_value = exc_type() if exc_type is not None else RuntimeError("unknown error")

    if isinstance(exc_value, KeyboardInterrupt):
        if not quiet:
            try:
                sys.stderr.write("Interrupted.\n")
                sys.stderr.flush()
            except Exception:
                pass
        return QwanError(code="CLI0002", message="Interrupted.", severity=Severity.WARNING)

    if isinstance(exc_value, QwanError):
        error = exc_value
    else:
        error = QwanError.from_exception(exc_value)
    stack_data: Optional[StackTraceData] = None
    if show_stack and not isinstance(exc_value, KeyboardInterrupt):
        try:
            stack_data = stacktrace_from_exception(exc_value, tb=exc_tb)
        except Exception:
            stack_data = None

    active_renderer = renderer
    if active_renderer is None:
        active_renderer = make_renderer(
            format,
            console=console,
            max_frames=max_frames,
            load_source=load_source,
        )
    try:
        if isinstance(active_renderer, HumanRenderer):
            active_renderer.print(error, console=console, stack=stack_data)
        elif isinstance(active_renderer, JsonRenderer):
            active_renderer.print(error, stack=stack_data)
        else:
            active_renderer.print(error, stack=stack_data)
    except BrokenPipeError:
        pass
    except Exception:
        # Never let the error reporter mask the original failure.
        try:
            sys.stderr.write(f"{error}\n")
            sys.stderr.flush()
        except Exception:
            pass

    if record:
        target = _resolve_history(history)
        if target is not None:
            try:
                context: dict[str, Any] = {"hook": "uncaught"}
                if exc_type is not None:
                    context["exception_type"] = exc_type.__name__
                target.add(error, context=context)
            except Exception:
                pass
    return error


def install_exception_hook(
    *,
    console: Any = None,
    renderer: Any = None,
    format: str = "human",
    record: bool = True,
    history: Any = None,
    load_source: bool = True,
    max_frames: int = 10,
    hide_library: bool = True,
    show_stack: bool = True,
    chain_previous: bool = False,
) -> Callable[..., Any]:
    """Install the CLI-aware ``sys.excepthook`` and return the new hook."""
    global _PREVIOUS_SYSEXCEPTHOOK, _INSTALLED_SYSEXCEPTHOOK
    _PREVIOUS_SYSEXCEPTHOOK = sys.excepthook
    previous = sys.excepthook

    def hook(
        exc_type: Optional[Type[BaseException]],
        exc_value: BaseException,
        exc_tb: Optional[TracebackType],
    ) -> None:
        # SystemExit must use Python's normal exit path.
        if issubclass(exc_type or SystemExit, SystemExit):
            if chain_previous and previous not in (None, hook):
                previous(exc_type, exc_value, exc_tb)
            return
        handle_exception(
            exc_type,
            exc_value,
            exc_tb,
            console=console,
            renderer=renderer,
            format=format,
            record=record,
            history=history,
            load_source=load_source,
            max_frames=max_frames,
            hide_library=hide_library,
            show_stack=show_stack,
        )
        if chain_previous and previous not in (None, hook):
            try:
                previous(exc_type, exc_value, exc_tb)
            except Exception:
                pass

    hook.__name__ = "qwan_excepthook"
    hook.__doc__ = "QWAN structured exception hook rendering pretty error boxes."
    _INSTALLED_SYSEXCEPTHOOK = hook
    sys.excepthook = hook
    return hook


def install_thread_exception_hook(
    *,
    console: Any = None,
    renderer: Any = None,
    format: str = "plain",
    record: bool = True,
    history: Any = None,
    load_source: bool = True,
    max_frames: int = 10,
    hide_library: bool = True,
    show_stack: bool = True,
) -> Callable[..., Any]:
    """Install ``threading.excepthook`` using plain rendering by default."""
    global _PREVIOUS_THREADING_EXCEPTHOOK, _INSTALLED_THREADING_EXCEPTHOOK
    previous = getattr(threading, "excepthook", None)
    _PREVIOUS_THREADING_EXCEPTHOOK = previous

    def hook(args: Any) -> None:
        exc_value = getattr(args, "exc_value", None)
        exc_type = getattr(args, "exc_type", None)
        exc_tb = getattr(args, "exc_traceback", None)
        thread = getattr(args, "thread", None)
        if exc_value is None:
            if previous is not None:
                previous(args)
            return
        if isinstance(exc_value, SystemExit):
            return
        thread_name = getattr(thread, "name", "thread")
        error = exc_value if isinstance(exc_value, QwanError) else QwanError.from_exception(exc_value)
        error.context.setdefault("thread", thread_name)
        stack_data = stacktrace_from_exception(exc_value, tb=exc_tb) if show_stack else None
        active_renderer = renderer or make_renderer(
            format,
            console=console,
            max_frames=max_frames,
            load_source=load_source,
        )
        try:
            active_renderer.print(error, stack=stack_data)
        except Exception:
            try:
                sys.stderr.write(f"[{thread_name}] {error}\n")
            except Exception:
                pass
        if record:
            target = _resolve_history(history)
            if target is not None:
                try:
                    target.add(error, context={"hook": "thread", "thread": thread_name})
                except Exception:
                    pass

    hook.__name__ = "qwan_thread_excepthook"
    _INSTALLED_THREADING_EXCEPTHOOK = hook
    if hasattr(threading, "excepthook"):
        threading.excepthook = hook  # type: ignore[assignment]
    return hook


def install_uncaught_hooks(
    *,
    console: Any = None,
    renderer: Any = None,
    format: str = "human",
    record: bool = True,
    history: Any = None,
    load_source: bool = True,
) -> tuple[Callable[..., Any], Callable[..., Any]]:
    """Install both ``sys.excepthook`` and ``threading.excepthook``."""
    sys_hook = install_exception_hook(
        console=console,
        renderer=renderer,
        format=format,
        record=record,
        history=history,
        load_source=load_source,
    )
    thread_hook = install_thread_exception_hook(
        console=console,
        renderer=renderer,
        format="plain" if format == "human" else format,
        record=record,
        history=history,
        load_source=load_source,
    )
    return sys_hook, thread_hook


def uninstall_exception_hook() -> None:
    """Restore the previous ``sys.excepthook``."""
    global _PREVIOUS_SYSEXCEPTHOOK, _INSTALLED_SYSEXCEPTHOOK
    if _PREVIOUS_SYSEXCEPTHOOK is not None:
        sys.excepthook = _PREVIOUS_SYSEXCEPTHOOK
    else:
        sys.excepthook = _ORIGINAL_SYSEXCEPTHOOK
    _PREVIOUS_SYSEXCEPTHOOK = None
    _INSTALLED_SYSEXCEPTHOOK = None


def uninstall_thread_exception_hook() -> None:
    """Restore the previous ``threading.excepthook``."""
    global _PREVIOUS_THREADING_EXCEPTHOOK, _INSTALLED_THREADING_EXCEPTHOOK
    if hasattr(threading, "excepthook"):
        if _PREVIOUS_THREADING_EXCEPTHOOK is not None:
            threading.excepthook = _PREVIOUS_THREADING_EXCEPTHOOK  # type: ignore[assignment]
        elif _ORIGINAL_THREADING_EXCEPTHOOK is not None:
            threading.excepthook = _ORIGINAL_THREADING_EXCEPTHOOK  # type: ignore[assignment]
    _PREVIOUS_THREADING_EXCEPTHOOK = None
    _INSTALLED_THREADING_EXCEPTHOOK = None


def uninstall_uncaught_hooks() -> None:
    uninstall_exception_hook()
    uninstall_thread_exception_hook()


class QwanErrorContext:
    """Context manager translating arbitrary exceptions into :class:`QwanError`.

    Existing :class:`QwanError` instances pass through with any missing
    context, causes, hints or source location enriched.  ``SystemExit`` and
    ``KeyboardInterrupt`` are never wrapped by default.
    """

    def __init__(
        self,
        code: str = "CLI0001",
        message: Optional[str] = None,
        *,
        category: Optional[ErrorCategory] = None,
        severity: Optional[Severity] = None,
        context: Optional[dict[str, Any]] = None,
        causes: Optional[Sequence[Any]] = None,
        fix_hints: Optional[Sequence[Any]] = None,
        source: Optional[SourceSpan] = None,
        record: bool = False,
        history: Any = None,
        pass_through: Sequence[Type[BaseException]] = (KeyboardInterrupt, SystemExit),
        include_chain: bool = True,
    ) -> None:
        self.code = code
        self.message = message
        self.category = category
        self.severity = severity
        self.context = dict(context or {})
        self.causes = list(causes or [])
        self.fix_hints = list(fix_hints or [])
        self.source = source
        self.record = record
        self.history = history
        self.pass_through = tuple(pass_through)
        self.include_chain = include_chain

    def __enter__(self) -> "QwanErrorContext":
        return self

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        tb: Optional[TracebackType],
    ) -> bool:
        if exc is None:
            return False
        if self.pass_through and isinstance(exc, self.pass_through):
            return False
        if isinstance(exc, QwanError):
            if self.context:
                for key, value in self.context.items():
                    exc.context.setdefault(key, value)
            for cause in self.causes:
                if isinstance(cause, ErrorCause):
                    exc.causes.append(cause)
                elif isinstance(cause, dict):
                    exc.causes.append(ErrorCause(
                        message=str(cause.get("message", "")),
                        code=cause.get("code"),
                    ))
                else:
                    exc.causes.append(ErrorCause(message=str(cause)))
            for hint in self.fix_hints:
                if isinstance(hint, FixHint):
                    exc.fix_hints.append(hint)
                elif isinstance(hint, dict):
                    exc.fix_hints.append(FixHint(
                        message=str(hint.get("message", "")),
                        command=hint.get("command"),
                        docs=hint.get("docs"),
                    ))
                else:
                    exc.fix_hints.append(FixHint(message=str(hint)))
            if self.source is not None and exc.source is None:
                exc.source = self.source
            if self.category is not None and exc.category == ErrorCategory.UNKNOWN:
                exc.category = self.category
            if self.severity is not None:
                exc.severity = self.severity
            if self.record:
                self._record(exc)
            return False

        wrapped = QwanError.from_exception(
            exc,
            code=self.code,
            message=self.message,
            category=self.category,
            severity=self.severity,
            context=self.context or None,
            fix_hints=self.fix_hints or None,
            source=self.source,
            include_chain=self.include_chain,
        )
        for cause in self.causes:
            if isinstance(cause, ErrorCause):
                wrapped.causes.append(cause)
            elif isinstance(cause, dict):
                wrapped.causes.append(ErrorCause(
                    message=str(cause.get("message", "")),
                    code=cause.get("code"),
                ))
            else:
                wrapped.causes.append(ErrorCause(message=str(cause)))
        if self.record:
            self._record(wrapped)
        raise wrapped from exc

    def _record(self, error: QwanError) -> None:
        target = _resolve_history(self.history)
        if target is not None:
            try:
                target.add(error, context={"hook": "context"})
            except Exception:
                pass


def qwan_error_context(
    code: str = "CLI0001",
    message: Optional[str] = None,
    *,
    category: Optional[ErrorCategory] = None,
    severity: Optional[Severity] = None,
    context: Optional[dict[str, Any]] = None,
    causes: Optional[Sequence[Any]] = None,
    fix_hints: Optional[Sequence[Any]] = None,
    source: Optional[SourceSpan] = None,
    record: bool = False,
    history: Any = None,
    include_chain: bool = True,
) -> QwanErrorContext:
    """Create a context manager that wraps failures with structured metadata."""
    return QwanErrorContext(
        code=code,
        message=message,
        category=category,
        severity=severity,
        context=context,
        causes=causes,
        fix_hints=fix_hints,
        source=source,
        record=record,
        history=history,
        include_chain=include_chain,
    )


def format_exception_text(
    exc: BaseException,
    *,
    format: str = "plain",
    stack: bool = True,
    max_frames: int = 10,
) -> str:
    """Convenience helper returning rendered text for an exception."""
    error = exc if isinstance(exc, QwanError) else QwanError.from_exception(exc)
    renderer = make_renderer(format, max_frames=max_frames)
    stack_data = stacktrace_from_exception(exc) if stack else None
    return renderer.render(error, stack=stack_data)


__all__ = [
    "handle_exception",
    "install_exception_hook",
    "install_thread_exception_hook",
    "install_uncaught_hooks",
    "uninstall_exception_hook",
    "uninstall_thread_exception_hook",
    "uninstall_uncaught_hooks",
    "QwanErrorContext",
    "qwan_error_context",
    "format_exception_text",
]
