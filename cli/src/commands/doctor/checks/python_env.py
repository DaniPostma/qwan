"""Python runtime and third-party dependency availability checks."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import platform as _platform
import sys
from typing import Optional

from ..models import CheckContext, CheckResult, Severity
from .common import make_result, manual_fix

MIN_PYTHON = (3, 10)
RECOMMENDED_PYTHON = (3, 11)


def check_python_version(ctx: CheckContext) -> CheckResult:
    version = ctx.python_version
    text = ".".join(str(p) for p in version)
    details = [
        f"Python {text} ({_platform.python_implementation()}) at {ctx.python_executable}",
        f"Platform: {ctx.platform}",
        f"Executable bits: {8 * (sys.maxsize.bit_length() + 1)}-bit interpreter",
    ]
    fixes = []
    if version < MIN_PYTHON:
        fixes.append(
            manual_fix(
                "fix-python-version",
                "Upgrade Python",
                f"QWAN CLI requires Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+; found {text}. "
                "Install a newer interpreter and recreate the virtual environment.",
                command="python3.11 -m venv .venv && . .venv/bin/activate",
            )
        )
        return make_result(
            Severity.FAIL,
            f"Python {text} is unsupported (requires {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+)",
            details=details,
            data={"version": text, "minimum": "3.10", "recommended": "3.11"},
            fixes=fixes,
        )
    if _platform.python_implementation() != "CPython":
        return make_result(
            Severity.WARN,
            f"Python {text} on non-CPython runtime ({_platform.python_implementation()})",
            details=details,
            data={"version": text, "implementation": _platform.python_implementation()},
        )
    if version < RECOMMENDED_PYTHON:
        fixes.append(
            manual_fix(
                "fix-python-recommended",
                "Consider Python 3.11+",
                "Python 3.10 is supported but 3.11+ is recommended for the built-in "
                "tomllib parser and Textual performance.",
            )
        )
        return make_result(
            Severity.WARN,
            f"Python {text} works but Python 3.11+ is recommended",
            details=details,
            data={"version": text, "minimum": "3.10", "recommended": "3.11"},
            fixes=fixes,
        )
    return make_result(
        Severity.PASS,
        f"Python {text} satisfies the CLI requirement",
        details=details,
        data={"version": text, "minimum": "3.10", "recommended": "3.11"},
    )


def _module_state(module: str) -> tuple[bool, Optional[str], Optional[str]]:
    try:
        spec = importlib.util.find_spec(module)
    except Exception as exc:  # noqa: BLE001 - broken package metadata should be reported
        return False, None, f"{type(exc).__name__}: {exc}"
    if spec is None:
        return False, None, None
    version: Optional[str] = None
    try:
        version = importlib.metadata.version(module)
    except importlib.metadata.PackageNotFoundError:
        dist_names = {"rich": "rich", "textual": "textual"}
        try:
            version = importlib.metadata.version(dist_names.get(module, module))
        except Exception:
            version = None
    except Exception:
        version = None
    origin = getattr(spec, "origin", None) or str(getattr(spec, "submodule_search_locations", "") or "")
    return True, version or origin or "present", None


def _dependency_check(module: str, display: str, purpose: str, optional: bool) -> CheckResult:
    available, version, error = _module_state(module)
    if available:
        return make_result(
            Severity.PASS,
            f"{display} {version} is available",
            details=[f"module: {module}", f"version: {version}", f"purpose: {purpose}"],
            data={"module": module, "available": True, "version": version},
        )
    severity = Severity.WARN
    summary = f"{display} is not importable ({purpose} unavailable)"
    fixes = [
        manual_fix(
            f"fix-dependency-{module}",
            f"Install {display}",
            f"Install {display} in the active environment so {purpose} is available.",
            command=f'"{ctx_python()}" -m pip install "{display}"',
        )
    ]
    details = [f"module: {module}", f"purpose: {purpose}"]
    if error:
        details.append(f"import probe error: {error}")
    if optional:
        details.append("optional dependency; plain-text fallback remains available")
    return make_result(
        severity,
        summary,
        details=details,
        data={"module": module, "available": False, "error": error},
        fixes=fixes,
    )


def ctx_python() -> str:
    return sys.executable or "python3"


def check_rich(ctx: CheckContext) -> CheckResult:
    result = _dependency_check("rich", "rich", "colored/structured plain output", optional=True)
    if result.severity is Severity.WARN:
        result.summary = "rich is not available; plain-text output fallback will be used"
    return result


def check_textual(ctx: CheckContext) -> CheckResult:
    result = _dependency_check("textual", "Textual", "interactive doctor TUI", optional=True)
    if result.severity is Severity.WARN:
        result.summary = "Textual is not available; the doctor TUI is disabled (plain output works)"
    return result


def check_toml_parser(ctx: CheckContext) -> CheckResult:
    has_tomllib = importlib.util.find_spec("tomllib") is not None
    if has_tomllib:
        return make_result(
            Severity.PASS,
            "TOML parser available via stdlib tomllib",
            details=["Python 3.11+ tomllib will be used for config parsing"],
            data={"backend": "tomllib"},
        )
    has_tomli = False
    try:
        has_tomli = importlib.util.find_spec("tomli") is not None
    except Exception:
        has_tomli = False
    if has_tomli:
        return make_result(
            Severity.PASS,
            "TOML parser available via tomli",
            details=["tomli fallback will be used for config parsing"],
            data={"backend": "tomli"},
        )
    return make_result(
        Severity.WARN,
        "No TOML parser available; config files cannot be parsed",
        details=[
            "Python 3.10 without tomli cannot parse qwan.toml",
            "Install tomli or upgrade to Python 3.11+",
        ],
        data={"backend": "unavailable"},
        fixes=[
            manual_fix(
                "fix-toml-parser",
                "Install tomli or upgrade Python",
                "Install tomli in the active environment or run under Python 3.11+.",
                command=f'"{sys.executable or "python3"}" -m pip install tomli',
            )
        ],
    )
