"""Structured error value model for the Run 4 Studio error/diagnostics UX.

The model is deliberately free of Rich, Textual, or any third-party import so
that views, boundaries, the diagnostics center, and fixture renderers can
construct and inspect errors without a terminal or TUI stack.  Every user-facing
error carries the six pieces required by ``docs/spec/studio-design.md`` §8.4:

1. a stable machine code (``E_*`` or a preserved backend code),
2. a plain headline,
3. what happened (detail/body),
4. the consequence/current state,
5. the next action,
6. optional fixes, docs link, source span, causes, context, and stack.

The concrete error raised by views and services is :class:`StudioError`; the
immutable value carried across boundaries/renderers/diagnostics is
:class:`ErrorInfo`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Iterable, Mapping, Optional, Sequence, Union


_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_BACKEND_CODE_RE = re.compile(r"^(?:QMS\d{4}|QW[A-Z0-9_]+)$")
_E_CODE_RE = re.compile(r"^E_[A-Z0-9_]+$")
_SAFE_CODE_CHARS = re.compile(r"[^A-Za-z0-9_]+")


class ErrorSeverity(str, Enum):
    """Severity ladder shared by errors, diagnostics, and the error center."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return {
            ErrorSeverity.INFO: 10,
            ErrorSeverity.WARNING: 20,
            ErrorSeverity.ERROR: 30,
            ErrorSeverity.CRITICAL: 40,
        }[self]

    @property
    def label(self) -> str:
        return self.value

    @property
    def is_error(self) -> bool:
        return self in (ErrorSeverity.ERROR, ErrorSeverity.CRITICAL)

    @property
    def token(self) -> str:
        """Semantic theme token used for the severity lead."""

        return {
            ErrorSeverity.INFO: "info",
            ErrorSeverity.WARNING: "warning",
            ErrorSeverity.ERROR: "error",
            ErrorSeverity.CRITICAL: "error",
        }[self]

    @property
    def glyph_name(self) -> str:
        return {
            ErrorSeverity.INFO: "info",
            ErrorSeverity.WARNING: "warning",
            ErrorSeverity.ERROR: "error",
            ErrorSeverity.CRITICAL: "error",
        }[self]

    @classmethod
    def parse(cls, value: Any, default: "ErrorSeverity" = None) -> "ErrorSeverity":  # type: ignore[assignment]
        if isinstance(value, cls):
            return value
        text = str(value or "").strip().lower()
        aliases = {
            "info": cls.INFO,
            "information": cls.INFO,
            "notice": cls.INFO,
            "warn": cls.WARNING,
            "warning": cls.WARNING,
            "err": cls.ERROR,
            "error": cls.ERROR,
            "fatal": cls.CRITICAL,
            "critical": cls.CRITICAL,
            "crash": cls.CRITICAL,
        }
        return aliases.get(text, default if default is not None else cls.ERROR)


class ErrorCategory(str, Enum):
    """High-level grouping for filtering, docs lookup, and exit codes."""

    USAGE = "usage"
    CONFIG = "config"
    THEME = "theme"
    IO = "io"
    PERMISSION = "permission"
    NOT_FOUND = "not_found"
    VALIDATION = "validation"
    PARSE = "parse"
    FORMAT = "format"
    MODEL = "model"
    RUNTIME = "runtime"
    BACKEND = "backend"
    INTEGRITY = "integrity"
    RETRIEVAL = "retrieval"
    INDEX = "index"
    PLUGIN = "plugin"
    OFFLINE = "offline"
    ENVIRONMENT = "environment"
    INTERNAL = "internal"
    UNKNOWN = "unknown"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ")

    @property
    def exit_code(self) -> int:
        return {
            ErrorCategory.USAGE: 2,
            ErrorCategory.CONFIG: 3,
            ErrorCategory.THEME: 3,
            ErrorCategory.NOT_FOUND: 4,
            ErrorCategory.PERMISSION: 6,
            ErrorCategory.BACKEND: 7,
            ErrorCategory.INTEGRITY: 8,
            ErrorCategory.OFFLINE: 8,
            ErrorCategory.ENVIRONMENT: 6,
            ErrorCategory.PLUGIN: 8,
            ErrorCategory.VALIDATION: 4,
            ErrorCategory.PARSE: 4,
            ErrorCategory.FORMAT: 5,
            ErrorCategory.MODEL: 4,
            ErrorCategory.INDEX: 4,
            ErrorCategory.RETRIEVAL: 7,
            ErrorCategory.IO: 1,
            ErrorCategory.RUNTIME: 1,
            ErrorCategory.INTERNAL: 1,
            ErrorCategory.UNKNOWN: 1,
        }.get(self, 1)

    @classmethod
    def parse(cls, value: Any, default: "ErrorCategory" = None) -> "ErrorCategory":  # type: ignore[assignment]
        if isinstance(value, cls):
            return value
        text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "not_found": cls.NOT_FOUND,
            "notfound": cls.NOT_FOUND,
            "missing": cls.NOT_FOUND,
            "io": cls.IO,
            "filesystem": cls.IO,
            "file": cls.IO,
            "theme": cls.THEME,
            "permission": cls.PERMISSION,
            "permissions": cls.PERMISSION,
            "validation": cls.VALIDATION,
            "parse": cls.PARSE,
            "syntax": cls.PARSE,
            "format": cls.FORMAT,
            "model": cls.MODEL,
            "runtime": cls.RUNTIME,
            "backend": cls.BACKEND,
            "native": cls.BACKEND,
            "integrity": cls.INTEGRITY,
            "checksum": cls.INTEGRITY,
            "retrieval": cls.RETRIEVAL,
            "index": cls.INDEX,
            "plugin": cls.PLUGIN,
            "offline": cls.OFFLINE,
            "environment": cls.ENVIRONMENT,
            "env": cls.ENVIRONMENT,
            "internal": cls.INTERNAL,
            "usage": cls.USAGE,
            "unknown": cls.UNKNOWN,
        }
        return aliases.get(text, default if default is not None else cls.UNKNOWN)


def normalize_code(code: Any, *, default: str = "E_INTERNAL") -> str:
    """Return a safe stable error code.

    CLI/Studio codes are upper-case ``E_*`` tokens.  Compiler ``QMSxxxx`` and
    other backend codes are preserved verbatim (upper-cased) rather than
    wrapped so diagnostics never lose the backend's identifier.
    """

    raw = str(code or "").strip()
    if not raw:
        return default
    compact = _SAFE_CODE_CHARS.sub("_", raw).strip("_")
    if not compact:
        return default
    upper = compact.upper()
    if _E_CODE_RE.match(upper):
        return upper
    if _BACKEND_CODE_RE.match(upper):
        return upper
    if upper.startswith("E_"):
        tail = _SAFE_CODE_CHARS.sub("_", upper[2:]).strip("_")
        return ("E_" + tail) if tail else default
    if upper.startswith("QMS") and len(upper) >= 4:
        return upper
    if re.match(r"^[A-Z0-9_]+$", upper) and upper not in {"ERROR", "ERR"}:
        return "E_" + upper
    return default


@dataclass(frozen=True)
class SourceSpan:
    """A 1-based source location; end positions and label are optional."""

    path: Optional[str] = None
    line: int = 1
    column: int = 1
    end_line: Optional[int] = None
    end_column: Optional[int] = None
    label: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", None if self.path is None else str(self.path))
        object.__setattr__(self, "line", max(1, _safe_int(self.line, 1)))
        object.__setattr__(self, "column", max(1, _safe_int(self.column, 1)))
        if self.end_line is not None:
            object.__setattr__(
                self, "end_line", max(self.line, _safe_int(self.end_line, self.line))
            )
        if self.end_column is not None:
            object.__setattr__(
                self, "end_column", max(1, _safe_int(self.end_column, self.column))
            )
        if self.label is not None:
            object.__setattr__(self, "label", str(self.label))

    @property
    def file(self) -> Optional[str]:
        return self.path

    @property
    def location(self) -> str:
        base = self.path or "<input>"
        return f"{base}:{self.line}:{self.column}"

    @property
    def short_location(self) -> str:
        base = self.path or "<input>"
        if self.column > 1:
            return f"{base}:{self.line}:{self.column}"
        return f"{base}:{self.line}"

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
    def from_dict(cls, data: Mapping[str, Any]) -> "SourceSpan":
        return cls(
            path=data.get("path", data.get("file")),
            line=_safe_int(data.get("line", 1), 1),
            column=_safe_int(data.get("column", 1), 1),
            end_line=data.get("end_line"),
            end_column=data.get("end_column"),
            label=data.get("label"),
        )


@dataclass(frozen=True)
class FixAction:
    """An actionable remediation shown as a button/key/palette route.

    ``command`` is a local CLI hint (for example ``qwan doctor``) validated by
    the caller; ``action_id`` is the host/palette action invoked when activated;
    ``docs_topic`` points at a local help/docs topic.  Fixes never embed a
    remote URL.
    """

    label: str
    action_id: str = ""
    description: str = ""
    command: str = ""
    docs_topic: str = ""
    palette_id: str = ""
    shortcuts: tuple[str, ...] = ()
    destructive: bool = False
    enabled: bool = True
    disabled_reason: str = ""
    kind: str = "action"
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "label", str(self.label or "").strip())
        object.__setattr__(self, "action_id", str(self.action_id or "").strip())
        object.__setattr__(self, "description", str(self.description or ""))
        object.__setattr__(self, "command", str(self.command or "").strip())
        object.__setattr__(self, "docs_topic", str(self.docs_topic or "").strip())
        object.__setattr__(self, "palette_id", str(self.palette_id or "").strip())
        shortcuts = tuple(str(item) for item in (self.shortcuts or ()) if str(item))
        object.__setattr__(self, "shortcuts", shortcuts)
        object.__setattr__(self, "destructive", bool(self.destructive))
        object.__setattr__(self, "enabled", bool(self.enabled))
        object.__setattr__(self, "disabled_reason", str(self.disabled_reason or ""))
        object.__setattr__(self, "kind", str(self.kind or "action"))
        object.__setattr__(self, "payload", dict(self.payload or {}))

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "label": self.label,
            "kind": self.kind,
            "enabled": self.enabled,
        }
        for key, value in (
            ("action_id", self.action_id),
            ("description", self.description),
            ("command", self.command),
            ("docs_topic", self.docs_topic),
            ("palette_id", self.palette_id),
            ("disabled_reason", self.disabled_reason),
        ):
            if value:
                data[key] = value
        if self.shortcuts:
            data["shortcuts"] = list(self.shortcuts)
        if self.destructive:
            data["destructive"] = True
        if self.payload:
            data["payload"] = dict(self.payload)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FixAction":
        return cls(
            label=str(data.get("label", "")),
            action_id=str(data.get("action_id", "")),
            description=str(data.get("description", "")),
            command=str(data.get("command", "")),
            docs_topic=str(data.get("docs_topic", "")),
            palette_id=str(data.get("palette_id", "")),
            shortcuts=tuple(data.get("shortcuts", ()) or ()),
            destructive=bool(data.get("destructive", False)),
            enabled=bool(data.get("enabled", True)),
            disabled_reason=str(data.get("disabled_reason", "")),
            kind=str(data.get("kind", "action")),
            payload=dict(data.get("payload", {}) or {}),
        )


# Backwards/ergonomically friendly alias used in older callers.
ActionableFix = FixAction


@dataclass(frozen=True)
class ErrorCause:
    """A related failure or contributing note, optionally with location."""

    message: str
    code: Optional[str] = None
    source: Optional[SourceSpan] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "message", str(self.message or "").strip())
        if self.code:
            object.__setattr__(self, "code", normalize_code(self.code))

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

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ErrorCause":
        source = data.get("source")
        return cls(
            message=str(data.get("message", "")),
            code=data.get("code"),
            source=SourceSpan.from_dict(source) if isinstance(source, Mapping) else None,
        )


_CauseLike = Union[ErrorCause, str, Mapping[str, Any]]
_FixLike = Union[FixAction, str, Mapping[str, Any]]


def _coerce_cause(value: _CauseLike) -> ErrorCause:
    if isinstance(value, ErrorCause):
        return value
    if isinstance(value, Mapping):
        source = value.get("source")
        if isinstance(source, Mapping):
            source = SourceSpan.from_dict(source)
        return ErrorCause(
            message=str(value.get("message", "")),
            code=value.get("code"),
            source=source if isinstance(source, SourceSpan) else None,
        )
    return ErrorCause(message=str(value))


def _coerce_fix(value: _FixLike) -> FixAction:
    if isinstance(value, FixAction):
        return value
    if isinstance(value, Mapping):
        return FixAction.from_dict(value)
    return FixAction(label=str(value))


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class ErrorInfo:
    """Immutable structured description of one user-facing error.

    ``what_happened`` is the detail/body; ``consequence`` states current state;
    ``next_action`` is the primary hint.  ``headline`` is the one-line plain
    headline naming the object/action.  Rendering never fabricates missing
    fields: empty strings are simply omitted, while the code and headline are
    always present.
    """

    code: str = "E_INTERNAL"
    headline: str = "Something went wrong"
    what_happened: str = ""
    consequence: str = ""
    next_action: str = ""
    severity: ErrorSeverity = ErrorSeverity.ERROR
    category: ErrorCategory = ErrorCategory.INTERNAL
    retryable: bool = False
    fixes: tuple[FixAction, ...] = ()
    causes: tuple[ErrorCause, ...] = ()
    context: Mapping[str, Any] = field(default_factory=dict)
    source: Optional[SourceSpan] = None
    details: str = ""
    docs_topic: str = ""
    docs_path: str = ""
    docs_anchor: str = ""
    help_topic: str = ""
    exit_code: Optional[int] = None
    component: str = ""
    stack: Any = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        code = normalize_code(self.code)
        object.__setattr__(self, "code", code)
        headline = str(self.headline or "").strip() or code
        object.__setattr__(self, "headline", headline)
        for name in (
            "what_happened",
            "consequence",
            "next_action",
            "details",
            "docs_topic",
            "docs_path",
            "docs_anchor",
            "help_topic",
            "component",
        ):
            object.__setattr__(self, name, str(getattr(self, name) or "").strip())
        object.__setattr__(self, "severity", ErrorSeverity.parse(self.severity))
        object.__setattr__(self, "category", ErrorCategory.parse(self.category))
        object.__setattr__(self, "retryable", bool(self.retryable))
        object.__setattr__(
            self, "fixes", tuple(_coerce_fix(item) for item in (self.fixes or ()))
        )
        object.__setattr__(
            self, "causes", tuple(_coerce_cause(item) for item in (self.causes or ()))
        )
        object.__setattr__(self, "context", dict(self.context or {}))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))
        if self.exit_code is not None:
            object.__setattr__(self, "exit_code", _safe_int(self.exit_code, 1))
        if self.docs_topic and not self.docs_path:
            try:
                from .docs import docs_link_for_topic

                link = docs_link_for_topic(self.docs_topic)
                if link is not None:
                    object.__setattr__(self, "docs_path", link.path)
                    if not self.docs_anchor:
                        object.__setattr__(self, "docs_anchor", link.anchor)
                    if not self.help_topic:
                        object.__setattr__(self, "help_topic", link.help_topic)
            except Exception:
                pass
        if not self.help_topic:
            object.__setattr__(self, "help_topic", code or "errors")

    @property
    def message(self) -> str:
        """Single-line message alias used by CLI/JSON envelopes."""

        return self.headline

    @property
    def detail(self) -> str:
        return self.what_happened or self.details

    @property
    def hint(self) -> str:
        return self.next_action

    @property
    def docs_target(self) -> str:
        if not self.docs_path:
            return ""
        if self.docs_anchor:
            return f"{self.docs_path}#{self.docs_anchor}"
        return self.docs_path

    @property
    def is_error(self) -> bool:
        return self.severity.is_error

    def with_context(self, **values: Any) -> "ErrorInfo":
        merged = dict(self.context)
        for key, value in values.items():
            if value is not None:
                merged[str(key)] = value
        return replace(self, context=merged)

    def with_fix(self, fix: _FixLike) -> "ErrorInfo":
        return replace(self, fixes=self.fixes + (_coerce_fix(fix),))

    def with_component(self, component: str) -> "ErrorInfo":
        if not component:
            return self
        return replace(self, component=str(component))

    def to_dict(self, *, include_empty: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {"code": self.code, "headline": self.headline}
        for key in ("what_happened", "consequence", "next_action", "details"):
            value = getattr(self, key)
            if value or include_empty:
                data[key] = value
        data["severity"] = self.severity.value
        data["category"] = self.category.value
        data["retryable"] = self.retryable
        if self.source is not None:
            data["source"] = self.source.to_dict()
        if self.causes:
            data["causes"] = [cause.to_dict() for cause in self.causes]
        if self.fixes:
            data["fixes"] = [fix.to_dict() for fix in self.fixes]
        if self.context:
            data["context"] = dict(self.context)
        if self.docs_path or self.docs_topic:
            data["docs"] = {
                key: value
                for key, value in (
                    ("topic", self.docs_topic),
                    ("path", self.docs_path),
                    ("anchor", self.docs_anchor),
                    ("help_topic", self.help_topic),
                )
                if value
            }
        elif self.help_topic:
            data["help_topic"] = self.help_topic
        if self.exit_code is not None:
            data["exit_code"] = self.exit_code
        if self.component:
            data["component"] = self.component
        if self.stack is not None:
            stack_dict = None
            to_dict = getattr(self.stack, "to_dict", None)
            if callable(to_dict):
                try:
                    stack_dict = to_dict()
                except Exception:
                    stack_dict = None
            data["stack"] = stack_dict if stack_dict is not None else self.stack
        if self.metadata:
            data["metadata"] = dict(self.metadata)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ErrorInfo":
        source = data.get("source")
        docs = data.get("docs") if isinstance(data.get("docs"), Mapping) else {}
        info = cls(
            code=str(data.get("code", "E_INTERNAL")),
            headline=str(data.get("headline", data.get("message", "Something went wrong"))),
            what_happened=str(data.get("what_happened", data.get("detail", ""))),
            consequence=str(data.get("consequence", "")),
            next_action=str(data.get("next_action", data.get("hint", ""))),
            severity=ErrorSeverity.parse(data.get("severity", "error")),
            category=ErrorCategory.parse(data.get("category", "unknown")),
            retryable=bool(data.get("retryable", False)),
            fixes=tuple(
                FixAction.from_dict(item)
                for item in (data.get("fixes", ()) or ())
                if isinstance(item, Mapping)
            ),
            causes=tuple(
                ErrorCause.from_dict(item)
                for item in (data.get("causes", ()) or ())
                if isinstance(item, Mapping)
            ),
            context=dict(data.get("context", {}) or {}),
            source=SourceSpan.from_dict(source) if isinstance(source, Mapping) else None,
            details=str(data.get("details", "")),
            docs_topic=str(docs.get("topic", data.get("docs_topic", ""))),
            docs_path=str(docs.get("path", data.get("docs_path", ""))),
            docs_anchor=str(docs.get("anchor", data.get("docs_anchor", ""))),
            help_topic=str(docs.get("help_topic", data.get("help_topic", ""))),
            exit_code=data.get("exit_code"),
            component=str(data.get("component", "")),
            stack=data.get("stack"),
            metadata=dict(data.get("metadata", {}) or {}),
        )
        return info


class StudioError(Exception):
    """Exception carrying a structured :class:`ErrorInfo`.

    Views and services raise ``StudioError`` (or any exception wrapped by an
    error boundary).  ``str(error)`` is a stable one-line form
    ``E_CODE: headline`` and never contains a raw traceback.
    """

    def __init__(
        self,
        code: str = "E_INTERNAL",
        headline: str = "",
        *,
        info: Optional[ErrorInfo] = None,
        what_happened: str = "",
        consequence: str = "",
        next_action: str = "",
        severity: Union[ErrorSeverity, str] = ErrorSeverity.ERROR,
        category: Union[ErrorCategory, str, None] = None,
        retryable: bool = False,
        fixes: Sequence[_FixLike] = (),
        causes: Sequence[_CauseLike] = (),
        context: Optional[Mapping[str, Any]] = None,
        source: Optional[SourceSpan] = None,
        details: str = "",
        docs_topic: str = "",
        docs_path: str = "",
        docs_anchor: str = "",
        help_topic: str = "",
        exit_code: Optional[int] = None,
        component: str = "",
        stack: Any = None,
        metadata: Optional[Mapping[str, Any]] = None,
    ) -> None:
        if info is None:
            normalized_code = normalize_code(code)
            resolved_category = category
            resolved_severity = severity
            resolved_fixes = tuple(fixes or ())
            resolved_docs = docs_topic
            resolved_help = help_topic
            try:
                from .registry import describe_code

                descriptor = describe_code(normalized_code)
            except Exception:
                descriptor = None
            if descriptor is not None:
                default_cat = descriptor.category
                if resolved_category is None:
                    resolved_category = default_cat
                if not resolved_severity or resolved_severity == ErrorSeverity.ERROR:
                    resolved_severity = descriptor.severity
                if not headline:
                    headline = descriptor.title
                if not what_happened:
                    what_happened = descriptor.what_happened
                if not consequence:
                    consequence = descriptor.consequence
                if not next_action:
                    next_action = descriptor.next_action
                if not resolved_fixes:
                    resolved_fixes = descriptor.fixes
                if not retryable:
                    retryable = descriptor.retryable
                if not resolved_docs:
                    resolved_docs = descriptor.docs_topic
                if not resolved_help:
                    resolved_help = descriptor.help_topic
                if exit_code is None:
                    exit_code = descriptor.exit_code
            if resolved_category is None:
                resolved_category = ErrorCategory.UNKNOWN
            info = ErrorInfo(
                code=normalized_code,
                headline=headline or normalized_code,
                what_happened=what_happened,
                consequence=consequence,
                next_action=next_action,
                severity=ErrorSeverity.parse(resolved_severity),
                category=ErrorCategory.parse(resolved_category),
                retryable=retryable,
                fixes=tuple(_coerce_fix(item) for item in resolved_fixes),
                causes=tuple(_coerce_cause(item) for item in (causes or ())),
                context=dict(context or {}),
                source=source,
                details=details,
                docs_topic=resolved_docs,
                docs_path=docs_path,
                docs_anchor=docs_anchor,
                help_topic=resolved_help,
                exit_code=exit_code,
                component=component,
                stack=stack,
                metadata=dict(metadata or {}),
            )
        self.info: ErrorInfo = info
        Exception.__init__(self, self.info.headline)

    # -- attribute facade -------------------------------------------------
    @property
    def code(self) -> str:
        return self.info.code

    @property
    def headline(self) -> str:
        return self.info.headline

    @property
    def message(self) -> str:
        return self.info.headline

    @property
    def what_happened(self) -> str:
        return self.info.what_happened

    @property
    def consequence(self) -> str:
        return self.info.consequence

    @property
    def next_action(self) -> str:
        return self.info.next_action

    @property
    def detail(self) -> str:
        return self.info.detail

    @property
    def hint(self) -> str:
        return self.info.next_action

    @property
    def severity(self) -> ErrorSeverity:
        return self.info.severity

    @property
    def category(self) -> ErrorCategory:
        return self.info.category

    @property
    def retryable(self) -> bool:
        return self.info.retryable

    @property
    def fixes(self) -> tuple[FixAction, ...]:
        return self.info.fixes

    @property
    def causes(self) -> tuple[ErrorCause, ...]:
        return self.info.causes

    @property
    def context(self) -> Mapping[str, Any]:
        return self.info.context

    @property
    def source(self) -> Optional[SourceSpan]:
        return self.info.source

    @property
    def docs_topic(self) -> str:
        return self.info.docs_topic

    @property
    def docs_path(self) -> str:
        return self.info.docs_path

    @property
    def help_topic(self) -> str:
        return self.info.help_topic

    @property
    def exit_code(self) -> Optional[int]:
        return self.info.exit_code

    @property
    def stack(self) -> Any:
        return self.info.stack

    def to_info(self) -> ErrorInfo:
        return self.info

    def to_dict(self) -> dict[str, Any]:
        return self.info.to_dict()

    def __str__(self) -> str:
        return f"{self.code}: {self.headline}"

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"StudioError(code={self.code!r}, headline={self.headline!r})"

    # -- construction helpers --------------------------------------------
    @classmethod
    def from_info(cls, info: ErrorInfo) -> "StudioError":
        error = cls.__new__(cls)
        error.info = info
        Exception.__init__(error, info.headline)
        return error

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StudioError":
        return cls.from_info(ErrorInfo.from_dict(data))

    @classmethod
    def wrap(
        cls,
        exc: BaseException,
        *,
        code: str = "",
        headline: str = "",
        component: str = "",
        category: Union[ErrorCategory, str, None] = None,
        context: Optional[Mapping[str, Any]] = None,
        retryable: Optional[bool] = None,
        source: Optional[SourceSpan] = None,
        stack: Any = None,
        include_stack: bool = True,
    ) -> "StudioError":
        """Wrap an arbitrary exception into a structured StudioError."""

        if isinstance(exc, StudioError):
            info = exc.info
            if component:
                info = info.with_component(component)
            if context:
                info = info.with_context(**dict(context))
            return cls.from_info(info)
        # Local import keeps models import-light; stack itself is stdlib only.
        try:
            from .stack import stacktrace_from_exception

            stack_ref = stack
            if stack_ref is None and include_stack:
                stack_ref = stacktrace_from_exception(exc)
        except Exception:
            stack_ref = stack
        resolved_code = code or _code_for_exception(exc)
        resolved_category = category
        if resolved_category is None:
            resolved_category = _category_for_exception(exc)
        try:
            from .registry import describe_code

            descriptor = describe_code(resolved_code)
        except Exception:
            descriptor = None
        if descriptor is not None:
            title = headline or descriptor.title
            happened = descriptor.what_happened
            consequence = descriptor.consequence
            next_action = descriptor.next_action
            fixes = descriptor.fixes
            sev = descriptor.severity
            retry = descriptor.retryable if retryable is None else retryable
            docs_topic = descriptor.docs_topic
            exit_code = descriptor.exit_code
        else:
            title = headline or (str(exc).strip() or type(exc).__name__)
            happened = str(exc).strip() or "An unexpected error interrupted the view."
            consequence = ""
            next_action = ""
            fixes = ()
            sev = ErrorSeverity.ERROR
            retry = bool(retryable)
            docs_topic = ""
            exit_code = None
        message = str(exc).strip()
        if not message or message == title:
            happened = descriptor.what_happened if descriptor is not None else ""
        elif descriptor is not None and message not in happened:
            happened = f"{happened} ({message})" if happened else message
        info = ErrorInfo(
            code=resolved_code,
            headline=title,
            what_happened=happened,
            consequence=consequence,
            next_action=next_action,
            severity=sev,
            category=ErrorCategory.parse(resolved_category),
            retryable=bool(retry),
            fixes=fixes,
            context=dict(context or {}),
            source=source,
            docs_topic=docs_topic,
            exit_code=exit_code,
            component=component,
            stack=stack_ref,
        )
        return cls.from_info(info)


def _code_for_exception(exc: BaseException) -> str:
    name = type(exc).__name__
    if isinstance(exc, FileNotFoundError):
        return "E_NOT_FOUND"
    if isinstance(exc, PermissionError):
        return "E_PERMISSION"
    if isinstance(exc, IsADirectoryError):
        return "E_IO"
    if isinstance(exc, (TimeoutError,)):
        return "E_TIMEOUT"
    if isinstance(exc, (ConnectionError,)):
        return "E_OFFLINE"
    if isinstance(exc, JSONDecodeErrorType()):
        return "E_PARSE"
    if isinstance(exc, KeyError):
        return "E_INVALID_STATE"
    if name in {"KeyboardInterrupt", "SystemExit", "CancelledError"}:
        return "E_CANCELLED"
    return "E_INTERNAL"


def _category_for_exception(exc: BaseException) -> ErrorCategory:
    if isinstance(exc, PermissionError):
        return ErrorCategory.PERMISSION
    if isinstance(exc, FileNotFoundError):
        return ErrorCategory.NOT_FOUND
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return ErrorCategory.BACKEND
    if isinstance(exc, (IsADirectoryError, OSError)):
        return ErrorCategory.IO
    if isinstance(exc, JSONDecodeErrorType()):
        return ErrorCategory.PARSE
    return ErrorCategory.INTERNAL


def JSONDecodeErrorType() -> type:  # noqa: N802 - intentionally type-factory style
    import json

    return json.JSONDecodeError


def coerce_error(value: Any, *, component: str = "", context: Optional[Mapping[str, Any]] = None) -> ErrorInfo:
    """Coerce an ErrorInfo/StudioError/exception/string/mapping into ErrorInfo."""

    if isinstance(value, ErrorInfo):
        info = value
        if component:
            info = info.with_component(component)
        if context:
            info = info.with_context(**dict(context))
        return info
    if isinstance(value, StudioError):
        info = value.info
        if component:
            info = info.with_component(component)
        if context:
            info = info.with_context(**dict(context))
        return info
    if isinstance(value, Mapping):
        info = ErrorInfo.from_dict(value)
        if component and not info.component:
            info = info.with_component(component)
        if context:
            info = info.with_context(**dict(context))
        return info
    if isinstance(value, BaseException):
        return StudioError.wrap(value, component=component, context=context).info
    text = str(value or "").strip()
    if text:
        return ErrorInfo(
            code="E_INTERNAL",
            headline=text,
            what_happened=text,
            component=component,
            context=dict(context or {}),
        )
    return ErrorInfo(
        code="E_INTERNAL",
        headline="Something went wrong",
        component=component,
        context=dict(context or {}),
    )


__all__ = [
    "ActionableFix",
    "ErrorCategory",
    "ErrorCause",
    "ErrorInfo",
    "ErrorSeverity",
    "FixAction",
    "SourceSpan",
    "StudioError",
    "coerce_error",
    "normalize_code",
]
