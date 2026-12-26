"""Diagnostic parsing and formatting.

Native ``qwan-compile`` output, bridge NDJSON frames, and plain compiler
stderr are normalized into :class:`~.models.Diagnostic` records. Supported
text forms include::

    model.qms:12:5: error: unknown opcode [QMS0102]
    model.qms:12:5: error[QMS0102]: unknown opcode
    model.qms:12:5: warning: QMS0201: unused tensor
    error[QMS0001]: unexpected token
    error: malformed header
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable, Optional

from .models import Diagnostic, normalize_severity

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

# file:line[:col]: severity: message [CODE]
_LOC_RE = re.compile(
    r"^(?P<file>[^\s:][^:]*):(?P<line>\d+)(?::(?P<col>\d+))?:\s*"
    r"(?P<severity>error|warning|warn|note|info|fatal|critical|hint)\s*:?\s*"
    r"(?:\[(?P<code_br>[A-Za-z][A-Za-z0-9_.\-]*)\]\s*:?|(?P<code_colon>[A-Za-z][A-Za-z0-9_.\-]*)\s*:\s*)?"
    r"(?P<message>.*)$",
    re.IGNORECASE,
)

# error[CODE]: message   or   error: CODE: message
_BARE_RE = re.compile(
    r"^\s*(?P<severity>error|warning|warn|note|info|fatal|critical|hint)\s*:?\s*"
    r"(?:\[(?P<code_br>[A-Za-z][A-Za-z0-9_.\-]*)\]\s*:?|(?P<code_colon>[A-Za-z][A-Za-z0-9_.\-]*)\s*:\s*)?"
    r"(?P<message>.*)$",
    re.IGNORECASE,
)

_TRAILING_CODE_RE = re.compile(r"^(?P<message>.*?)\s+\[(?P<code>[A-Za-z][A-Za-z0-9_.\-]*)\]\s*$")


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return strip_ansi(str(value)).strip()


def parse_diagnostic_object(raw: dict[str, Any]) -> Diagnostic:
    """Normalize a JSON diagnostic object.

    Accepts the studio bridge shape, a nested ``{"diagnostic": {...}}`` frame,
    and common compiler JSON keys.
    """

    if isinstance(raw.get("diagnostic"), dict):
        raw = raw["diagnostic"]
    if isinstance(raw.get("error"), dict) and "message" not in raw and "msg" not in raw:
        raw = raw["error"]

    severity = normalize_severity(raw.get("severity", raw.get("level", raw.get("type"))))
    code = raw.get("code", raw.get("id", raw.get("rule", ""))) or ""
    message = raw.get("message", raw.get("msg", raw.get("text", ""))) or ""
    file = raw.get("file", raw.get("path", raw.get("source")))
    line = raw.get("line", raw.get("lineNumber", raw.get("lineno")))
    column = raw.get("column", raw.get("col", raw.get("columnNumber")))

    diag = Diagnostic(
        severity=severity,
        code=_clean_text(code),
        message=_clean_text(message),
        file=_clean_text(file) or None,
        line=_positive_int(line),
        column=_positive_int(column),
    )
    if not diag.message and diag.code:
        diag.message = diag.code
    return diag


def _positive_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        out = int(value)
    except (TypeError, ValueError):
        return None
    return out if out > 0 else None


def _split_code_message(message: str) -> tuple[str, str]:
    """Split ``CODE: message`` or trailing ``[CODE]`` into (code, message)."""

    text = message.strip()
    # Strip a trailing [CODE].
    trailing = _TRAILING_CODE_RE.match(text)
    if trailing and trailing.group("message").strip():
        return trailing.group("code"), trailing.group("message").strip()
    # Leading CODE: message where code looks like QMS0123 / LEX001 / E042.
    m = re.match(r"^(?P<code>[A-Za-z][A-Za-z0-9_]*\d+[A-Za-z0-9_]*)\s*:\s*(?P<msg>.+)$", text)
    if m:
        return m.group("code"), m.group("msg").strip()
    return "", text


def parse_diagnostic_line(line: str) -> Optional[Diagnostic]:
    """Parse one line of compiler output. Returns ``None`` for non-diagnostics."""

    text = strip_ansi(line).strip()
    if not text:
        return None

    # JSON line (diagnostic frame or bare diagnostic object).
    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            if obj.get("type") in ("diagnostic", "error", "log", "progress", "result"):
                if obj.get("type") == "diagnostic" and isinstance(obj.get("diagnostic"), dict):
                    return parse_diagnostic_object(obj["diagnostic"])
                if obj.get("type") == "error" and isinstance(obj.get("error"), dict):
                    return parse_diagnostic_object(obj["error"])
                return None
            if any(k in obj for k in ("message", "msg", "code", "severity", "level")):
                return parse_diagnostic_object(obj)
        return None

    m = _LOC_RE.match(text)
    if m:
        code = _clean_text(m.group("code_br") or m.group("code_colon"))
        message = _clean_text(m.group("message"))
        if not code:
            code, message = _split_code_message(message)
        return Diagnostic(
            severity=normalize_severity(m.group("severity")),
            code=code,
            message=message or "compiler diagnostic",
            file=_clean_text(m.group("file")) or None,
            line=_positive_int(m.group("line")),
            column=_positive_int(m.group("col")),
        )

    m = _BARE_RE.match(text)
    if m:
        code = _clean_text(m.group("code_br") or m.group("code_colon"))
        message = _clean_text(m.group("message"))
        if not code:
            code, message = _split_code_message(message)
        return Diagnostic(
            severity=normalize_severity(m.group("severity")),
            code=code,
            message=message or "compiler diagnostic",
        )
    return None


def parse_diagnostics_text(text: str) -> list[Diagnostic]:
    out: list[Diagnostic] = []
    for line in text.splitlines():
        diag = parse_diagnostic_line(line)
        if diag is not None:
            out.append(diag)
    return out


def parse_json_diagnostics(payload: Any) -> list[Diagnostic]:
    """Extract diagnostics from a JSON payload (list, dict, or nested error)."""

    out: list[Diagnostic] = []
    if payload is None:
        return out
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return parse_diagnostics_text(payload)
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                out.append(parse_diagnostic_object(item))
        return out
    if isinstance(payload, dict):
        if isinstance(payload.get("diagnostics"), list):
            for item in payload["diagnostics"]:
                if isinstance(item, dict):
                    out.append(parse_diagnostic_object(item))
        elif "diagnostic" in payload and isinstance(payload["diagnostic"], dict):
            out.append(parse_diagnostic_object(payload))
        elif isinstance(payload.get("error"), dict):
            out.extend(parse_json_diagnostics(payload["error"]))
        elif payload.get("message") or payload.get("msg"):
            out.append(parse_diagnostic_object(payload))
    return out


def diagnostic_from_error_payload(error: dict[str, Any], default_code: str = "COMPILE_ERROR") -> list[Diagnostic]:
    """Convert a bridge ``error`` payload into diagnostics.

    If the payload carries structured diagnostics they are used; otherwise a
    single diagnostic is synthesized from ``code``/``message``.
    """

    diags = parse_json_diagnostics(error)
    if diags:
        return diags
    code = _clean_text(error.get("code")) or default_code
    message = _clean_text(error.get("message")) or "compilation failed"
    return [Diagnostic(severity="error", code=code, message=message)]


def format_diagnostic(diag: Diagnostic) -> str:
    """Canonical single-line form: ``file:line:col: severity[code]: message``."""

    loc = diag.location()
    sev = f"{diag.severity}[{diag.code}]" if diag.code else diag.severity
    return f"{loc}: {sev}: {diag.message}"


def format_diagnostics_text(diagnostics: Iterable[Diagnostic]) -> str:
    return "\n".join(format_diagnostic(d) for d in diagnostics)


def diagnostic_counts(diagnostics: Iterable[Diagnostic]) -> tuple[int, int, int]:
    errors = warnings = infos = 0
    for d in diagnostics:
        if d.severity == "error":
            errors += 1
        elif d.severity == "warning":
            warnings += 1
        else:
            infos += 1
    return errors, warnings, infos


def merge_diagnostics(*groups: Iterable[Diagnostic]) -> list[Diagnostic]:
    """Flatten and deduplicate diagnostics while preserving order."""

    seen: set[tuple[Any, ...]] = set()
    out: list[Diagnostic] = []
    for group in groups:
        for diag in group:
            key = diag.key()
            if key in seen:
                continue
            seen.add(key)
            out.append(diag)
    return out
