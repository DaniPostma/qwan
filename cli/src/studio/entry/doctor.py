"""Built-in diagnostics for the global ``qwan-studio`` entry point.

Used when ``studio.lifecycle`` does not provide a doctor handler.  Checks are
read-only and never import Textual/Rich eagerly: they only probe module
availability, metadata, PATH and project files.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, TextIO

from .version import __version__
from .errors import Diagnostic, EXIT_BACKEND, EXIT_PLATFORM
from .projects import ProjectRef

REQUIRED_COMPLETIONS = (
    "qwan.bash",
    "_qwan",
    "qwan.fish",
    "qwan.ps1",
    "qwan-studio.bash",
    "_qwan-studio",
    "qwan-studio.fish",
    "qwan-studio.ps1",
)
REQUIRED_COMMANDS = ("qwan", "qwan-studio")


def _module_spec(name: str):
    try:
        return importlib.util.find_spec(name)
    except Exception:
        return None


def _package_version(name: str) -> str:
    try:
        return str(importlib.metadata.version(name))
    except Exception:
        return ""


def _completion_dir_candidates() -> list[Path]:
    candidates: list[Path] = []
    explicit = os.environ.get("QWAN_COMPLETIONS_DIR", "").strip()
    if explicit:
        candidates.append(Path(explicit).expanduser())
    try:
        repo = Path(__file__).resolve().parents[4]
        candidates.append(repo / "scripts" / "install" / "shim" / "completions")
    except Exception:
        pass
    data_dir = os.environ.get("QWAN_DATA_DIR", "").strip()
    if data_dir:
        candidates.append(Path(data_dir).expanduser() / "share" / "completions")
        candidates.append(Path(data_dir).expanduser() / "completions")
    prefix = os.environ.get("QWAN_PREFIX", "").strip()
    if prefix:
        root = Path(prefix).expanduser()
        candidates.append(root / "share" / "qwan" / "completions")
        candidates.append(root / "share" / "qwan" / "current" / "completions")
    home = Path(os.environ.get("HOME", "~")).expanduser()
    xdg_data = Path(os.environ.get("XDG_DATA_HOME", str(home / ".local" / "share"))).expanduser()
    candidates.append(xdg_data / "qwan" / "completions")
    config = Path(os.environ.get("XDG_CONFIG_HOME", str(home / ".config"))).expanduser()
    candidates.append(config / "fish" / "completions")
    candidates.append(config / "powershell" / "completions")
    return candidates


def _check_python() -> Diagnostic:
    version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info < (3, 10):
        return Diagnostic(
            "python",
            "error",
            f"Python {version} is older than the required 3.10",
            hint="Install Python 3.10+ and re-run the QWAN installer",
            exit_code=EXIT_PLATFORM,
        )
    return Diagnostic("python", "ok", f"Python {version}")


def _check_studio_shell() -> Diagnostic:
    spec = _module_spec("studio.shell")
    if spec is None:
        return Diagnostic(
            "studio_shell",
            "error",
            "studio.shell package is not importable",
            hint="Install the QWAN CLI package from cli/ or set PYTHONPATH to cli/src",
            exit_code=EXIT_BACKEND,
        )
    return Diagnostic("studio_shell", "ok", "studio.shell is importable")


def _check_optional_module(module: str, distribution: str, label: str) -> Diagnostic:
    spec = _module_spec(module)
    if spec is None:
        return Diagnostic(
            module,
            "warn",
            f"{label} is not installed (plain fallback will be used)",
            hint=f"Install qwan-cli with its dependencies or pip install {distribution}",
        )
    version = _package_version(distribution)
    detail = f"{label} {version}".strip() if version else f"{label} available"
    return Diagnostic(module, "ok", detail)


def _check_qwan_cli() -> Diagnostic:
    if _module_spec("qwan_cli") is None:
        return Diagnostic(
            "qwan_cli",
            "warn",
            "qwan CLI is not importable (lifecycle fallbacks may be unavailable)",
            hint="Install the QWAN CLI package or keep cli/src on PYTHONPATH",
        )
    return Diagnostic("qwan_cli", "ok", "qwan_cli is importable")


def _check_lifecycle() -> Diagnostic:
    if _module_spec("studio.lifecycle") is None:
        return Diagnostic(
            "lifecycle",
            "warn",
            "studio.lifecycle not present; using built-in fallbacks",
            hint="This is expected when the lifecycle package has not been installed",
        )
    return Diagnostic("lifecycle", "ok", "studio.lifecycle is importable")


def _check_completions() -> Diagnostic:
    checked: list[str] = []
    for directory in _completion_dir_candidates():
        checked.append(str(directory))
        try:
            if not directory.is_dir():
                continue
        except OSError:
            continue
        present = [name for name in REQUIRED_COMPLETIONS if (directory / name).is_file()]
        if len(present) == len(REQUIRED_COMPLETIONS):
            return Diagnostic(
                "completions",
                "ok",
                f"completion scripts found in {directory}",
                meta={"dir": str(directory), "files": present},
            )
        if present:
            missing = [name for name in REQUIRED_COMPLETIONS if name not in present]
            return Diagnostic(
                "completions",
                "warn",
                f"partial completion set in {directory}; missing: {', '.join(missing)}",
                hint="Reinstall completions from scripts/install/shim/completions/",
                meta={"dir": str(directory)},
            )
    return Diagnostic(
        "completions",
        "warn",
        "completion scripts were not found in standard locations",
        hint="Copy scripts/install/shim/completions/* into your shell completion directory",
        meta={"checked": checked},
    )


def _check_path_command(name: str, env: Mapping[str, str]) -> Diagnostic:
    found = shutil.which(name, path=env.get("PATH"))
    if not found:
        return Diagnostic(
            name,
            "warn",
            f"{name} is not on PATH",
            hint=(
                "Add the shim directory to PATH (see scripts/install/shim/path.sh) "
                "and restart your shell"
            ),
            meta={"path": env.get("PATH", "")},
        )
    path = Path(found)
    detail = f"{name} resolves to {found}"
    try:
        if not os.access(str(path), os.X_OK):
            return Diagnostic(
                name,
                "error",
                detail + " (not executable)",
                hint=f"chmod +x the {name} shim or reinstall",
                exit_code=EXIT_BACKEND,
            )
    except OSError:
        pass
    return Diagnostic(name, "ok", detail, meta={"resolved": found})


def _check_path(env: Mapping[str, str]) -> Diagnostic:
    """Backward-compatible single check for the primary `qwan` command."""

    return _check_path_command("qwan", env)


def _check_project(project: Optional[ProjectRef]) -> list[Diagnostic]:
    if project is None:
        return []
    result = [
        Diagnostic(
            "project",
            "ok",
            f"{project.name} ({project.path_str}, source: {project.source})",
            meta=project.to_dict(),
        )
    ]
    if project.has_config:
        result.append(
            Diagnostic(
                "project_config",
                "ok",
                f"{project.config_str} is present",
            )
        )
    else:
        result.append(
            Diagnostic(
                "project_config",
                "warn",
                f"{project.config_str or str(project.path / 'qwan.json')} was not found",
                hint="Open a QWAN project directory, or initialize one with 'qwan init'",
            )
        )
    if project.model:
        result.append(Diagnostic("project_model", "ok", f"model candidate: {project.model}"))
    return result


def run_checks(
    project: Optional[ProjectRef] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
) -> list[Diagnostic]:
    """Run all built-in diagnostics and return their results."""

    source_env = os.environ if env is None else env
    checks: list[Diagnostic] = [
        _check_python(),
        Diagnostic("studio_entry", "ok", f"qwan-studio {__version__}"),
        _check_studio_shell(),
        _check_optional_module("textual", "textual", "Textual"),
        _check_optional_module("rich", "rich", "Rich"),
        _check_qwan_cli(),
        _check_lifecycle(),
        _check_completions(),
        *(_check_path_command(name, source_env) for name in REQUIRED_COMMANDS),
    ]
    checks.extend(_check_project(project))
    return checks


def exit_code_for(diagnostics: Sequence[Diagnostic]) -> int:
    """Return the first error exit code, or 0 when there are no errors."""

    for diagnostic in diagnostics:
        if diagnostic.status == "error":
            return int(diagnostic.exit_code or 1)
    return 0


def render_text(
    diagnostics: Sequence[Diagnostic],
    *,
    version: str = __version__,
    stream: Optional[TextIO] = None,
) -> None:
    out = stream if stream is not None else sys.stdout
    ok = sum(1 for item in diagnostics if item.status == "ok")
    warn = sum(1 for item in diagnostics if item.status == "warn")
    fail = sum(1 for item in diagnostics if item.status == "error")
    out.write(f"qwan-studio doctor {version}\n")
    for item in diagnostics:
        marker = {"ok": "ok", "warn": "warn", "error": "fail"}.get(item.status, item.status)
        out.write(f"[{marker}] {item.name}: {item.detail}\n")
        if item.hint:
            out.write(f"       hint: {item.hint}\n")
    out.write(f"summary: {ok} ok, {warn} warning(s), {fail} error(s)\n")
    out.flush()


def render_json(
    diagnostics: Sequence[Diagnostic],
    *,
    version: str = __version__,
    project: Optional[ProjectRef] = None,
    stream: Optional[TextIO] = None,
) -> None:
    out = stream if stream is not None else sys.stdout
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "ok": exit_code_for(diagnostics) == 0,
        "status": "ok" if exit_code_for(diagnostics) == 0 else "error",
        "command": "qwan-studio doctor",
        "data": {
            "version": version,
            "checks": [item.to_dict() for item in diagnostics],
            "project": project.to_dict() if project is not None else None,
        },
        "diagnostics": [],
        "error": None,
    }
    if payload["ok"] is False:
        first_error = next((item for item in diagnostics if item.status == "error"), None)
        payload["status"] = "error"
        if first_error is not None:
            payload["error"] = {
                "code": "E_DOCTOR_FAILED",
                "message": f"{first_error.name}: {first_error.detail}",
                "exit_code": exit_code_for(diagnostics),
                "hint": first_error.hint or None,
            }
    try:
        out.write(json.dumps(payload, ensure_ascii=False) + "\n")
        out.flush()
    except BrokenPipeError:
        pass
    except OSError:
        pass


def run_doctor(
    project: Optional[ProjectRef] = None,
    *,
    json_mode: bool = False,
    env: Optional[Mapping[str, str]] = None,
    stream: Optional[TextIO] = None,
) -> int:
    """Run diagnostics, render, and return a process exit code."""

    diagnostics = run_checks(project, env=env)
    code = exit_code_for(diagnostics)
    if json_mode:
        render_json(diagnostics, project=project, stream=stream)
    else:
        render_text(diagnostics, stream=stream)
    return code


__all__ = [
    "REQUIRED_COMMANDS",
    "REQUIRED_COMPLETIONS",
    "exit_code_for",
    "render_json",
    "render_text",
    "run_checks",
    "run_doctor",
]
