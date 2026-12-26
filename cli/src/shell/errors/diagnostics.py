"""Diagnostic bundle model, collection and redaction for ``qwan diag``.

A bundle is a JSON-serialisable snapshot of the environment, versions,
configuration, recent structured errors and the redaction report.  No network
calls, no telemetry and no full environment dump are performed.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import re
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence, Union

from .models import QwanError


REDACTED = "<REDACTED>"


# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------

_SECRET_KEY_RE = re.compile(
    r"(?i)^(?:(?:[a-z0-9]+[_-])*)?"
    r"(?:api[_-]?key|apikey|access[_-]?token|refresh[_-]?token|id[_-]?token|"
    r"auth[_-]?token|token|secret|client[_-]?secret|password|passwd|pwd|"
    r"authorization|proxy[_-]?authorization|cookie|set[_-]?cookie|"
    r"credentials?|private[_-]?key|session[_-]?id|bearer)$"
)

_STRING_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "bearer_token",
        re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]{4,}"),
        r"\1" + REDACTED,
    ),
    (
        "authorization_header",
        re.compile(r"(?im)\b(Authorization|Proxy-Authorization|Cookie|Set-Cookie)\s*[:=]\s*[^\r\n]+"),
        r"\1: " + REDACTED,
    ),
    (
        "secret_assignment",
        re.compile(
            r"(?i)\b([A-Za-z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|AUTH)[A-Za-z0-9_]*)"
            r"\s*=\s*([^\s'\"\\]+)"
        ),
        r"\1=" + REDACTED,
    ),
    (
        "secret_cli_flag",
        re.compile(
            r"(?i)(--?(?:token|password|passwd|secret|api-key|apikey|auth)(?:=|\s+))(\S+)"
        ),
        r"\1" + REDACTED,
    ),
    (
        "url_credentials",
        re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)([^/\s:@]+)(?::[^/\s@]*)?@"),
        r"\1" + REDACTED + "@",
    ),
    (
        "api_key_literal",
        re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{8,})\b"),
        REDACTED,
    ),
    (
        "jwt_literal",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        REDACTED,
    ),
]


class Redactor:
    """Recursively scrubs secrets and user-home paths from diagnostic data."""

    def __init__(
        self,
        *,
        home: Optional[str] = None,
        extra_patterns: Optional[Iterable[tuple[str, Union[str, re.Pattern[str]], str]]] = None,
        redact_home: bool = True,
    ) -> None:
        if home is None:
            try:
                home = str(Path.home())
            except Exception:
                home = ""
        self.home = home.rstrip("/\\") if home and home not in ("/", "\\") else ""
        self.redact_home = redact_home
        self._rules: list[tuple[str, re.Pattern[str], str]] = list(_STRING_RULES)
        if extra_patterns:
            for name, pattern, replacement in extra_patterns:
                compiled = pattern if isinstance(pattern, re.Pattern) else re.compile(str(pattern))
                self._rules.append((str(name), compiled, str(replacement)))
        self._records: list[tuple[str, str]] = []
        self._lock = threading.Lock()

    # -------------------------------------------------------------- reporting
    def reset(self) -> None:
        with self._lock:
            self._records.clear()

    def _record(self, path: str, rule: str) -> None:
        with self._lock:
            self._records.append((path or "<root>", rule))

    @property
    def redacted_count(self) -> int:
        with self._lock:
            return len(self._records)

    def report(self) -> dict[str, Any]:
        with self._lock:
            records = list(self._records)
        fields = sorted({path for path, _ in records})
        rules = sorted({rule for _, rule in records})
        return {
            "applied": bool(records),
            "count": len(records),
            "fields": fields,
            "rules": rules,
        }

    # -------------------------------------------------------------- predicates
    @staticmethod
    def is_secret_key(key: Any) -> bool:
        return bool(_SECRET_KEY_RE.match(str(key).strip()))

    # -------------------------------------------------------------- primitives
    def redact_string(self, value: str, *, path: str = "") -> str:
        text = value
        changed = False
        for rule_name, pattern, replacement in self._rules:
            new_text, count = pattern.subn(replacement, text)
            if count:
                text = new_text
                changed = True
                self._record(path, rule_name)
        if self.redact_home and self.home and self.home in text:
            text = text.replace(self.home, "~")
            changed = True
            self._record(path, "home_path")
        if changed:
            return text
        return text

    def redact(self, data: Any, *, path: str = "") -> Any:
        """Return a redacted deep copy of *data*."""
        if isinstance(data, Mapping):
            result: dict[Any, Any] = {}
            for key, value in data.items():
                key_text = str(key)
                child_path = f"{path}.{key_text}" if path else key_text
                if self.is_secret_key(key_text):
                    result[key] = REDACTED
                    self._record(child_path, "secret_key")
                else:
                    result[key] = self.redact(value, path=child_path)
            return result
        if isinstance(data, (list, tuple)):
            return [self.redact(item, path=f"{path}[{index}]") for index, item in enumerate(data)]
        if isinstance(data, (set, frozenset)):
            return [self.redact(item, path=f"{path}[{index}]") for index, item in enumerate(sorted(data, key=str))]
        if isinstance(data, Path):
            return self.redact_string(str(data), path=path)
        if isinstance(data, str):
            return self.redact_string(data, path=path)
        if data is None or isinstance(data, (bool, int, float)):
            return data
        if isinstance(data, bytes):
            return f"<{len(data)} bytes>"
        try:
            return self.redact_string(str(data), path=path)
        except Exception:
            return f"<{type(data).__name__}>"


def redact_data(
    data: Any,
    *,
    home: Optional[str] = None,
    extra_patterns: Optional[Iterable[tuple[str, Union[str, re.Pattern[str]], str]]] = None,
) -> tuple[Any, dict[str, Any]]:
    """Redact *data* and return ``(redacted_data, redaction_report)``."""
    redactor = Redactor(home=home, extra_patterns=extra_patterns)
    cleaned = redactor.redact(data)
    return cleaned, redactor.report()


# ---------------------------------------------------------------------------
# Error history ring buffer
# ---------------------------------------------------------------------------

class ErrorHistory:
    """Thread-safe bounded history of structured errors."""

    def __init__(self, maxlen: int = 50) -> None:
        self.maxlen = max(1, int(maxlen))
        self._entries: deque[dict[str, Any]] = deque(maxlen=self.maxlen)
        self._lock = threading.Lock()

    def add(self, error: Union[QwanError, BaseException], *, context: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if not isinstance(error, QwanError):
            error = QwanError.from_exception(error)
        entry = error.to_dict()
        entry["timestamp"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        entry["timestamp_unix"] = time.time()
        if context:
            ctx = dict(entry.get("context") or {})
            ctx.update(context)
            entry["context"] = ctx
        with self._lock:
            self._entries.append(entry)
        return entry

    def recent(self, limit: Optional[int] = None) -> list[dict[str, Any]]:
        with self._lock:
            entries = list(self._entries)
        entries.reverse()  # newest first
        if limit is not None:
            entries = entries[: max(0, int(limit))]
        return [dict(entry) for entry in entries]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


GLOBAL_HISTORY = ErrorHistory(maxlen=50)


def record_error(
    error: Union[QwanError, BaseException],
    *,
    context: Optional[dict[str, Any]] = None,
    history: Optional[ErrorHistory] = None,
) -> dict[str, Any]:
    target = history if history is not None else GLOBAL_HISTORY
    return target.add(error, context=context)


# ---------------------------------------------------------------------------
# Collection helpers
# ---------------------------------------------------------------------------

DEFAULT_ENV_KEYS: tuple[str, ...] = (
    "TERM",
    "COLORTERM",
    "NO_COLOR",
    "FORCE_COLOR",
    "CI",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "SHELL",
    "PYTHONIOENCODING",
    "QWAN_HOME",
    "QWAN_CONFIG",
    "QWAN_MODEL",
    "QWAN_LOG_LEVEL",
    "QWAN_THEME",
    "QWAN_DEBUG",
)

DEFAULT_ENV_PREFIXES: tuple[str, ...] = ("QWAN_",)


def collect_env(
    *,
    environ: Optional[Mapping[str, str]] = None,
    prefixes: Sequence[str] = DEFAULT_ENV_PREFIXES,
    keys: Sequence[str] = DEFAULT_ENV_KEYS,
    include_all: bool = False,
) -> dict[str, str]:
    source = os.environ if environ is None else environ
    key_set = set(keys)
    result: dict[str, str] = {}
    for key in sorted(source):
        if include_all or key in key_set or any(key.startswith(prefix) for prefix in prefixes):
            value = source[key]
            result[key] = str(value)
    return result


def _package_version(*names: str) -> str:
    for name in names:
        try:
            return importlib.metadata.version(name)
        except Exception:
            continue
    return "unknown"


def collect_versions() -> dict[str, str]:
    versions: dict[str, str] = {
        "python": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "python_build": " ".join(platform.python_build()),
        "platform": platform.platform(),
        "qwan": _package_version("qwan", "qwan-cli", "qwan_cli"),
        "qwan_core": os.environ.get("QWAN_CORE_VERSION", "unknown"),
        "rich": _package_version("rich"),
        "textual": _package_version("textual"),
    }
    return versions


def collect_system(
    *,
    environ: Optional[Mapping[str, str]] = None,
    argv: Optional[Sequence[str]] = None,
    cwd: Optional[Union[str, Path]] = None,
) -> dict[str, Any]:
    try:
        current_cwd = str(cwd) if cwd is not None else os.getcwd()
    except Exception:
        current_cwd = "unknown"
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "os_version": platform.version(),
        "platform": sys.platform,
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "python_executable": sys.executable,
        "cwd": current_cwd,
        "argv": list(sys.argv if argv is None else argv),
        "pid": os.getpid(),
    }


def discover_config_paths(environ: Optional[Mapping[str, str]] = None) -> list[Path]:
    source = os.environ if environ is None else environ
    paths: list[Path] = []
    env_config = source.get("QWAN_CONFIG")
    if env_config:
        for part in str(env_config).split(os.pathsep):
            part = part.strip()
            if part:
                paths.append(Path(part).expanduser())
    xdg = source.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    paths.append(base / "qwan" / "config.toml")
    paths.append(base / "qwan" / "config.json")
    paths.append(Path.home() / ".qwan" / "config.toml")
    paths.append(Path.home() / ".qwan" / "config.json")
    deduped: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path)
        if key not in seen:
            seen.add(key)
            deduped.append(path)
    return deduped


def _parse_config_text(text: str, suffix: str) -> Any:
    if suffix.lower() == ".json":
        return json.loads(text)
    try:
        import tomllib  # type: ignore[import-not-found]
    except Exception:
        try:
            import tomli as tomllib  # type: ignore[no-redef]
        except Exception as exc:  # pragma: no cover - Python 3.10 without tomli
            raise ValueError("TOML parser unavailable (install tomli on Python 3.10)") from exc
    return tomllib.loads(text)


def load_config_snapshot(
    paths: Optional[Sequence[Union[str, Path]]] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
    max_bytes: int = 1024 * 1024,
) -> dict[str, Any]:
    candidates = [Path(p).expanduser() for p in paths] if paths is not None else discover_config_paths(environ)
    files: dict[str, Any] = {}
    errors: list[dict[str, str]] = []
    for path in candidates:
        try:
            if not path.exists():
                continue
            if not path.is_file():
                errors.append({"path": str(path), "message": "configuration path is not a regular file"})
                continue
            if path.stat().st_size > max_bytes:
                errors.append({"path": str(path), "message": f"configuration file exceeds {max_bytes} bytes"})
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            data = _parse_config_text(text, path.suffix)
            files[str(path)] = data
        except Exception as exc:
            errors.append({"path": str(path), "message": f"{type(exc).__name__}: {exc}"})
    return {"files": files, "errors": errors}


# ---------------------------------------------------------------------------
# Bundle model
# ---------------------------------------------------------------------------

@dataclass
class DiagnosticBundle:
    """Portable diagnostics snapshot exported by ``qwan diag``."""

    schema_version: str = "1.0"
    generated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    versions: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    system: dict[str, Any] = field(default_factory=dict)
    config: Any = field(default_factory=dict)
    recent_errors: list[dict[str, Any]] = field(default_factory=list)
    redaction: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "generated_at": self.generated_at,
            "versions": dict(self.versions),
            "env": dict(self.env),
            "system": dict(self.system),
            "config": self.config,
            "recent_errors": [dict(item) for item in self.recent_errors],
            "redaction": dict(self.redaction),
        }

    def to_json(self, *, indent: Optional[int] = 2) -> str:
        return json.dumps(
            self.to_dict(),
            indent=indent,
            ensure_ascii=False,
            default=str,
        )

    def to_text(self) -> str:
        lines: list[str] = []
        lines.append(f"QWAN diagnostics bundle (schema {self.schema_version})")
        lines.append(f"Generated: {self.generated_at}")
        lines.append("")
        lines.append("Versions:")
        for key in sorted(self.versions):
            lines.append(f"  {key}: {self.versions[key]}")
        lines.append("")
        lines.append("Environment:")
        if self.env:
            for key in sorted(self.env):
                lines.append(f"  {key}={self.env[key]}")
        else:
            lines.append("  (none captured)")
        lines.append("")
        lines.append("System:")
        for key in sorted(self.system):
            lines.append(f"  {key}: {self.system[key]}")
        lines.append("")
        lines.append("Configuration:")
        config_text = json.dumps(self.config, indent=2, ensure_ascii=False, default=str)
        for line in config_text.splitlines():
            lines.append(f"  {line}")
        lines.append("")
        lines.append(f"Recent errors ({len(self.recent_errors)}):")
        if not self.recent_errors:
            lines.append("  (none)")
        for entry in self.recent_errors:
            severity = entry.get("severity", "error")
            code = entry.get("code", "CLI0001")
            message = entry.get("message", "")
            timestamp = entry.get("timestamp", "")
            lines.append(f"  [{timestamp}] {severity}[{code}]: {message}")
            if entry.get("file"):
                lines.append(f"    at {entry['file']}:{entry.get('line', 1)}:{entry.get('column', 1)}")
            for note in entry.get("notes") or entry.get("causes") or []:
                if isinstance(note, dict):
                    lines.append(f"    note: {note.get('message', '')}")
                else:
                    lines.append(f"    note: {note}")
            for hint in entry.get("fix_hints") or []:
                if isinstance(hint, dict):
                    text = hint.get("message", "")
                    if hint.get("command"):
                        text += f" (`{hint['command']}`)"
                    lines.append(f"    hint: {text}")
                else:
                    lines.append(f"    hint: {hint}")
            if entry.get("docs_url"):
                lines.append(f"    docs: {entry['docs_url']}")
        lines.append("")
        redaction = self.redaction or {}
        if redaction.get("applied"):
            lines.append(
                f"Redaction: {redaction.get('count', 0)} value(s) scrubbed "
                f"in {len(redaction.get('fields', []))} field(s) "
                f"(rules: {', '.join(redaction.get('rules', []))})"
            )
        else:
            lines.append("Redaction: no sensitive values detected")
        return "\n".join(lines)

    def write(self, path: Union[str, Path], *, indent: Optional[int] = 2) -> Path:
        target = Path(path).expanduser()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(self.to_json(indent=indent) + "\n", encoding="utf-8")
        except OSError as exc:
            raise QwanError(
                code="CLI0701",
                message=f"Could not write diagnostics bundle to {target}: {exc}",
                context={"path": str(target)},
            ) from exc
        return target


def collect_diagnostics(
    *,
    config: Any = None,
    config_paths: Optional[Sequence[Union[str, Path]]] = None,
    history: Optional[ErrorHistory] = None,
    limit: int = 20,
    environ: Optional[Mapping[str, str]] = None,
    include_all_env: bool = False,
    redactor: Optional[Redactor] = None,
    argv: Optional[Sequence[str]] = None,
    cwd: Optional[Union[str, Path]] = None,
) -> DiagnosticBundle:
    """Collect a redacted diagnostic bundle from the current process."""
    source = os.environ if environ is None else environ
    env_raw = collect_env(environ=source, include_all=include_all_env)
    versions = collect_versions()
    system = collect_system(environ=source, argv=argv, cwd=cwd)
    if config is not None:
        config_raw: Any = config
    else:
        config_raw = load_config_snapshot(config_paths, environ=source)
    history_obj = history if history is not None else GLOBAL_HISTORY
    recent = history_obj.recent(limit)

    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "versions": versions,
        "env": env_raw,
        "system": system,
        "config": config_raw,
        "recent_errors": recent,
    }
    if redactor is None:
        home: Optional[str]
        try:
            home = str(Path.home())
        except Exception:
            home = None
        redactor = Redactor(home=home)
    cleaned = redactor.redact(payload)
    report = redactor.report()
    return DiagnosticBundle(
        schema_version=str(cleaned.get("schema_version", "1.0")),
        generated_at=str(cleaned.get("generated_at", payload["generated_at"])),
        versions=dict(cleaned.get("versions") or {}),
        env=dict(cleaned.get("env") or {}),
        system=dict(cleaned.get("system") or {}),
        config=cleaned.get("config", {}),
        recent_errors=list(cleaned.get("recent_errors") or []),
        redaction=report,
    )


def export_diagnostics(
    path: Optional[Union[str, Path]] = None,
    *,
    format: str = "json",
    bundle: Optional[DiagnosticBundle] = None,
    config: Any = None,
    config_paths: Optional[Sequence[Union[str, Path]]] = None,
    history: Optional[ErrorHistory] = None,
    limit: int = 20,
    environ: Optional[Mapping[str, str]] = None,
    redactor: Optional[Redactor] = None,
) -> Union[str, Path]:
    """Return a rendered bundle, or write it to *path* when supplied."""
    snapshot = bundle or collect_diagnostics(
        config=config,
        config_paths=config_paths,
        history=history,
        limit=limit,
        environ=environ,
        redactor=redactor,
    )
    fmt = str(format or "json").strip().lower()
    if fmt in ("json", "application/json"):
        rendered = snapshot.to_json() + "\n"
    elif fmt in ("text", "plain", "human"):
        rendered = snapshot.to_text() + "\n"
    else:
        raise ValueError(f"unknown diagnostics format: {format!r} (expected json or text)")
    if path is None:
        return rendered
    target = Path(path).expanduser()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered, encoding="utf-8")
    except OSError as exc:
        raise QwanError(
            code="CLI0701",
            message=f"Could not write diagnostics bundle to {target}: {exc}",
            context={"path": str(target)},
        ) from exc
    return target


__all__ = [
    "REDACTED",
    "Redactor",
    "redact_data",
    "ErrorHistory",
    "GLOBAL_HISTORY",
    "record_error",
    "DEFAULT_ENV_KEYS",
    "DEFAULT_ENV_PREFIXES",
    "collect_env",
    "collect_versions",
    "collect_system",
    "discover_config_paths",
    "load_config_snapshot",
    "DiagnosticBundle",
    "DiagBundle",
    "collect_diagnostics",
    "export_diagnostics",
]

DiagBundle = DiagnosticBundle
