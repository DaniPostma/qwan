"""Structured error model shared by the QWAN CLI and shell.

Every user-facing failure is represented as a :class:`QwanError` carrying a
stable machine *code*, a *category*, a *severity*, optional source location,
context values, causes/notes, fix hints and a documentation link.  The model
is intentionally dependency-free so it can be constructed from commands,
the compiler frontend, the runtime bridge and the TUI alike.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Union


class ErrorCategory(str, Enum):
    """High-level grouping used for filtering and colour selection."""

    USAGE = "usage"
    CONFIG = "config"
    IO = "io"
    PARSE = "parse"
    VALIDATION = "validation"
    FORMAT = "format"
    MODEL = "model"
    RUNTIME = "runtime"
    ENVIRONMENT = "environment"
    PERMISSION = "permission"
    NOT_FOUND = "not_found"
    INTERNAL = "internal"
    UNKNOWN = "unknown"


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return {
            Severity.INFO: 10,
            Severity.WARNING: 20,
            Severity.ERROR: 30,
            Severity.CRITICAL: 40,
        }[self]

    @property
    def is_error(self) -> bool:
        return self in (Severity.ERROR, Severity.CRITICAL)

    @classmethod
    def parse(cls, value: Union["Severity", str]) -> "Severity":
        if isinstance(value, Severity):
            return value
        key = str(value).strip().lower()
        for item in cls:
            if item.value == key:
                return item
        return cls.ERROR


@dataclass
class SourceSpan:
    """A 1-based source location; end positions are optional."""

    path: Optional[str] = None
    line: int = 1
    column: int = 1
    end_line: Optional[int] = None
    end_column: Optional[int] = None
    label: Optional[str] = None

    def __post_init__(self) -> None:
        self.line = max(1, int(self.line or 1))
        self.column = max(1, int(self.column or 1))
        if self.end_line is not None:
            self.end_line = max(self.line, int(self.end_line))
        if self.end_column is not None:
            self.end_column = max(1, int(self.end_column))

    @property
    def file(self) -> Optional[str]:
        return self.path

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "path": self.path,
            "line": self.line,
            "column": self.column,
        }
        if self.end_line is not None:
            data["end_line"] = self.end_line
        if self.end_column is not None:
            data["end_column"] = self.end_column
        if self.label:
            data["label"] = self.label
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SourceSpan":
        return cls(
            path=data.get("path", data.get("file")),
            line=int(data.get("line", 1) or 1),
            column=int(data.get("column", 1) or 1),
            end_line=data.get("end_line"),
            end_column=data.get("end_column"),
            label=data.get("label"),
        )


@dataclass
class ErrorCause:
    """A note explaining why the error happened (or a related location)."""

    message: str
    code: Optional[str] = None
    source: Optional[SourceSpan] = None

    def __str__(self) -> str:
        if self.code:
            return f"{self.message} [{self.code}]"
        return self.message

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"message": self.message}
        if self.code:
            data["code"] = self.code
        if self.source is not None:
            data["source"] = self.source.to_dict()
        return data


@dataclass
class FixHint:
    """An actionable suggestion for resolving the error."""

    message: str
    command: Optional[str] = None
    docs: Optional[str] = None

    def __str__(self) -> str:
        if self.command:
            return f"{self.message} (`{self.command}`)"
        return self.message

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"message": self.message}
        if self.command:
            data["command"] = self.command
        if self.docs:
            data["docs"] = self.docs
        return data


CauseLike = Union[ErrorCause, str, dict[str, Any]]
HintLike = Union[FixHint, str, dict[str, Any]]


def _coerce_cause(value: CauseLike) -> ErrorCause:
    if isinstance(value, ErrorCause):
        return value
    if isinstance(value, dict):
        source = value.get("source")
        if isinstance(source, dict):
            source = SourceSpan.from_dict(source)
        return ErrorCause(
            message=str(value.get("message", "")),
            code=value.get("code"),
            source=source if isinstance(source, SourceSpan) else None,
        )
    return ErrorCause(message=str(value))


def _coerce_hint(value: HintLike) -> FixHint:
    if isinstance(value, FixHint):
        return value
    if isinstance(value, dict):
        return FixHint(
            message=str(value.get("message", "")),
            command=value.get("command"),
            docs=value.get("docs"),
        )
    return FixHint(message=str(value))


@dataclass
class QwanError(Exception):
    """Structured error with machine code, context and remediation hints."""

    code: str = "CLI0001"
    message: str = ""
    category: Optional[ErrorCategory] = None
    severity: Optional[Severity] = None
    source: Optional[SourceSpan] = None
    causes: list[ErrorCause] = field(default_factory=list)
    fix_hints: list[FixHint] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)
    docs_slug: Optional[str] = None
    details: dict[str, Any] = field(default_factory=dict)
    _docs_url: Optional[str] = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)
        self.code = str(self.code or "CLI0001").strip()
        self.message = str(self.message or "").strip()
        if self.category is None or self.severity is None or self._docs_url is None:
            try:
                from .registry import lookup_code
            except Exception:  # pragma: no cover - registry always available
                lookup_code = None  # type: ignore[assignment]
            info = lookup_code(self.code) if lookup_code is not None else None
            if info is not None:
                if self.category is None:
                    self.category = info.category
                if self.severity is None:
                    self.severity = info.severity
                if self._docs_url is None and info.docs_path:
                    from .registry import docs_url_for

                    self._docs_url = docs_url_for(self.code)
                if not self.message:
                    self.message = info.summary
                if not self.fix_hints and info.fix_hints:
                    self.fix_hints = [FixHint(message=h) for h in info.fix_hints]
        if self.category is None:
            self.category = ErrorCategory.UNKNOWN
        if self.severity is None:
            self.severity = Severity.ERROR
        if not self.message:
            self.message = "An unexpected error occurred."
        self.causes = [_coerce_cause(c) for c in (self.causes or [])]
        self.fix_hints = [_coerce_hint(h) for h in (self.fix_hints or [])]
        if self.context is None:
            self.context = {}
        if self.details is None:
            self.details = {}

    # ------------------------------------------------------------------ API
    @property
    def docs_url(self) -> Optional[str]:
        if self._docs_url:
            return self._docs_url
        try:
            from .registry import docs_url_for

            return docs_url_for(self.code)
        except Exception:  # pragma: no cover
            return None

    @property
    def title(self) -> str:
        try:
            from .registry import lookup_code

            info = lookup_code(self.code)
        except Exception:  # pragma: no cover
            info = None
        return info.title if info is not None else self.code

    @property
    def notes(self) -> list[str]:
        return [str(c) for c in self.causes]

    def add_cause(
        self,
        message: str,
        *,
        code: Optional[str] = None,
        source: Optional[SourceSpan] = None,
    ) -> "QwanError":
        self.causes.append(ErrorCause(message=str(message), code=code, source=source))
        return self

    def add_hint(
        self,
        message: str,
        *,
        command: Optional[str] = None,
        docs: Optional[str] = None,
    ) -> "QwanError":
        self.fix_hints.append(FixHint(message=str(message), command=command, docs=docs))
        return self

    def with_context(self, **values: Any) -> "QwanError":
        self.context.update(values)
        return self

    def __str__(self) -> str:
        prefix = ""
        if self.source is not None:
            location = f"{self.source.path or '<input>'}:{self.source.line}:{self.source.column}"
            prefix = f"{location}: "
        return f"{prefix}{self.severity.value}[{self.code}]: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "severity": self.severity.value if self.severity else "error",
            "code": self.code,
            "message": self.message,
            "category": self.category.value if self.category else "unknown",
        }
        if self.source is not None:
            data["source"] = self.source.to_dict()
            if self.source.path is not None:
                data["file"] = self.source.path
            data["line"] = self.source.line
            data["column"] = self.source.column
            if self.source.end_line is not None:
                data["end_line"] = self.source.end_line
            if self.source.end_column is not None:
                data["end_column"] = self.source.end_column
        if self.causes:
            data["causes"] = [c.to_dict() for c in self.causes]
            data["notes"] = [c.message for c in self.causes]
        if self.fix_hints:
            data["fix_hints"] = [h.to_dict() for h in self.fix_hints]
        if self.context:
            data["context"] = dict(self.context)
        if self.details:
            data["details"] = dict(self.details)
        url = self.docs_url
        if url:
            data["docs_url"] = url
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "QwanError":
        source = data.get("source")
        span: Optional[SourceSpan] = None
        if isinstance(source, SourceSpan):
            span = source
        elif isinstance(source, dict):
            span = SourceSpan.from_dict(source)
        elif data.get("file") is not None or data.get("line") is not None:
            span = SourceSpan(
                path=data.get("file"),
                line=int(data.get("line", 1) or 1),
                column=int(data.get("column", 1) or 1),
                end_line=data.get("end_line"),
                end_column=data.get("end_column"),
            )
        category_value = data.get("category")
        category: Optional[ErrorCategory] = None
        if category_value is not None:
            try:
                category = ErrorCategory(str(category_value))
            except ValueError:
                category = ErrorCategory.UNKNOWN
        severity_value = data.get("severity")
        severity = Severity.parse(severity_value) if severity_value is not None else None
        causes = data.get("causes") or []
        if not causes and data.get("notes"):
            causes = [{"message": str(n)} for n in data["notes"]]
        return cls(
            code=str(data.get("code", "CLI0001")),
            message=str(data.get("message", "")),
            category=category,
            severity=severity,
            source=span,
            causes=[_coerce_cause(c) for c in causes],
            fix_hints=[_coerce_hint(h) for h in (data.get("fix_hints") or [])],
            context=dict(data.get("context") or {}),
            docs_slug=data.get("docs_slug"),
            details=dict(data.get("details") or {}),
            _docs_url=data.get("docs_url"),
        )

    @classmethod
    def from_exception(
        cls,
        exc: BaseException,
        *,
        code: Optional[str] = None,
        message: Optional[str] = None,
        context: Optional[dict[str, Any]] = None,
        fix_hints: Optional[list[HintLike]] = None,
        source: Optional[SourceSpan] = None,
        include_chain: bool = True,
        category: Optional[ErrorCategory] = None,
        severity: Optional[Severity] = None,
    ) -> "QwanError":
        """Wrap an arbitrary exception into a :class:`QwanError`.

        Already-structured errors are returned unchanged apart from optional
        context/hint enrichment.
        """
        if isinstance(exc, QwanError):
            if context:
                exc.context.update(context)
            for hint in fix_hints or []:
                exc.fix_hints.append(_coerce_hint(hint))
            if source is not None and exc.source is None:
                exc.source = source
            return exc

        mapped_code = code or _exception_code(exc)
        mapped_message = message
        if mapped_message is None:
            text = str(exc).strip()
            mapped_message = text or type(exc).__name__
        ctx: dict[str, Any] = {
            "exception_type": type(exc).__name__,
            "exception_module": type(exc).__module__,
        }
        if context:
            ctx.update(context)
        causes: list[ErrorCause] = []
        if include_chain:
            seen = {id(exc)}
            cursor = exc.__cause__ or exc.__context__
            depth = 0
            while cursor is not None and id(cursor) not in seen and depth < 5:
                seen.add(id(cursor))
                text = str(cursor).strip() or type(cursor).__name__
                causes.append(
                    ErrorCause(
                        message=f"{type(cursor).__name__}: {text}",
                        code=_exception_code(cursor) if _exception_code(cursor) != "CLI0001" else None,
                    )
                )
                cursor = cursor.__cause__ or cursor.__context__
                depth += 1
        hints = list(fix_hints or [])
        return cls(
            code=mapped_code,
            message=mapped_message,
            category=category,
            severity=severity,
            source=source,
            causes=causes,
            fix_hints=hints,
            context=ctx,
        )


def _exception_code(exc: BaseException) -> str:
    """Map built-in exception types onto stable CLI error codes."""
    if isinstance(exc, QwanError):
        return exc.code
    if isinstance(exc, FileNotFoundError):
        return "CLI0301"
    if isinstance(exc, PermissionError):
        return "CLI0302"
    if isinstance(exc, FileExistsError):
        return "CLI0303"
    if isinstance(exc, TimeoutError):
        return "CLI0602"
    if isinstance(exc, IsADirectoryError):
        return "CLI0304"
    if isinstance(exc, NotADirectoryError):
        return "CLI0304"
    if isinstance(exc, OSError):
        return "CLI0304"
    try:
        import json as _json

        if isinstance(exc, _json.JSONDecodeError):
            return "CLI0202"
    except Exception:  # pragma: no cover
        pass
    if isinstance(exc, UnicodeDecodeError):
        return "CLI0401"
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        return "CLI0402"
    if isinstance(exc, (ImportError, ModuleNotFoundError)):
        return "CLI0004"
    if isinstance(exc, MemoryError):
        return "CLI0603"
    return "CLI0001"
