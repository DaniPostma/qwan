"""Adapters between the A03 entry point, installer scripts, and lifecycle CLI.

The A03 ``studio.entry.lifecycle_bridge`` invokes lifecycle handlers with a
subset of keyword arguments (``request``, ``argv``, ``args``, ``json_mode``,
``interactive``, ``stream``/``out``/``err``, ``options``, ...).  This module
normalizes those variations into one :class:`LifecycleInvocation` so the CLI
and the bridge agree on flags, streams, environment, and exit codes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import sys
from typing import Any, Mapping, Optional, Sequence, TextIO

from .installer import LIFECYCLE_ROUTE_FLAGS, entry_installer_contract
from .models import EXIT_USAGE, LifecycleError


ACTIONS = ("doctor", "update", "uninstall", "version", "rollback")
ACTION_ALIASES = {
    "diag": "doctor",
    "diagnose": "doctor",
    "upgrade": "update",
    "rollback": "rollback",
    "uninstall": "uninstall",
    "version": "version",
    "--doctor": "doctor",
    "--update": "update",
    "--uninstall": "uninstall",
}


@dataclass
class LifecycleInvocation:
    """Fully resolved request passed to lifecycle command implementations."""

    action: str
    argv: list[str] = field(default_factory=list)
    project: Optional[str] = None
    json_mode: bool = False
    interactive: bool = True
    dry_run: bool = False
    env: dict[str, str] = field(default_factory=lambda: dict(os.environ))
    stdout: TextIO = field(default_factory=lambda: sys.stdout)
    stderr: TextIO = field(default_factory=lambda: sys.stderr)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "argv": list(self.argv),
            "project": self.project,
            "json_mode": self.json_mode,
            "interactive": self.interactive,
            "dry_run": self.dry_run,
        }


def _attr_or_key(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj:
                return obj[name]
        return default
    for name in names:
        if hasattr(obj, name):
            try:
                value = getattr(obj, name)
            except Exception:
                continue
            if callable(value):
                continue
            return value
    return default


def _normalise_action(value: Any) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return "doctor"
    if text in ACTION_ALIASES:
        return ACTION_ALIASES[text]
    if text.startswith("--"):
        mapped = LIFECYCLE_ROUTE_FLAGS.get(text.lstrip("-"))
        if mapped:
            return text.lstrip("-")
    if text in ACTIONS:
        return text
    raise LifecycleError(
        f"unknown lifecycle action: {value!r}",
        code="E_USAGE",
        exit_code=EXIT_USAGE,
        hints=[f"use one of: {', '.join(ACTIONS)}"],
    )


def _arg_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, Sequence):
        return [str(item) for item in value]
    return []


def _bool_attr(obj: Any, *names: str) -> Optional[bool]:
    value = _attr_or_key(obj, *names, default=None)
    if value is None:
        return None
    return bool(value)


def _stream(value: Any, fallback: TextIO) -> TextIO:
    if value is None:
        return fallback
    if hasattr(value, "write"):
        return value
    return fallback


def normalize_invocation(
    *,
    action: Optional[str] = None,
    request: Any = None,
    options: Any = None,
    argv: Optional[Sequence[str]] = None,
    args: Optional[Sequence[str]] = None,
    project: Optional[str] = None,
    json_mode: Optional[bool] = None,
    interactive: Optional[bool] = None,
    dry_run: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
    stdout: Any = None,
    out: Any = None,
    stream: Any = None,
    stderr: Any = None,
    err: Any = None,
) -> LifecycleInvocation:
    """Resolve any bridge/CLI combination into a :class:`LifecycleInvocation`."""

    req = request if request is not None else options
    raw_action = action or _attr_or_key(req, "action", "name", "route", "action_name", default=None)
    lowered_args = _arg_list(args)
    raw_argv = _arg_list(argv)
    if not raw_argv and lowered_args:
        raw_argv = lowered_args
    if not raw_argv:
        raw_argv = _arg_list(_attr_or_key(req, "argv", "args", default=None))

    # The bridge may hand ``main`` the route as the first token.
    if raw_argv and raw_argv[0] in ACTIONS:
        if raw_action is None or str(raw_action).strip().lower() == raw_argv[0]:
            raw_action = raw_action or raw_argv[0]
            raw_argv = raw_argv[1:]
    if raw_argv and raw_argv[0].startswith("--") and raw_argv[0][2:] in ACTIONS:
        token = raw_argv[0][2:]
        if raw_action is None or str(raw_action).strip().lower() == token:
            raw_action = raw_action or token
            raw_argv = raw_argv[1:]

    resolved_action = _normalise_action(raw_action)

    resolved_project = project
    if resolved_project is None:
        resolved_project = _attr_or_key(req, "project", "project_path", "project_dir", "path", default=None)
    if resolved_project is not None:
        resolved_project = str(resolved_project)

    resolved_json = json_mode
    if resolved_json is None:
        resolved_json = _bool_attr(req, "json_mode", "json")
    resolved_json = bool(resolved_json) or ("--json" in raw_argv)

    resolved_interactive = interactive
    if resolved_interactive is None:
        resolved_interactive = _bool_attr(req, "interactive", "tty")
    if resolved_interactive is None:
        try:
            resolved_interactive = bool(sys.stdin.isatty() and sys.stdout.isatty())
        except Exception:
            resolved_interactive = False

    resolved_dry_run = dry_run
    if resolved_dry_run is None:
        resolved_dry_run = _bool_attr(req, "dry_run", "dryRun")
    resolved_dry_run = bool(resolved_dry_run) or ("--dry-run" in raw_argv) or ("-n" in raw_argv)

    raw_env = env if env is not None else _attr_or_key(req, "env", default=None)
    resolved_env = dict(os.environ if raw_env is None else raw_env)

    out_stream = stdout if stdout is not None else out
    if out_stream is None:
        out_stream = stream
    if out_stream is None:
        out_stream = _attr_or_key(req, "stream", "out", "stdout", default=None)
    resolved_stdout = _stream(out_stream, sys.stdout)

    err_stream = stderr if stderr is not None else err
    if err_stream is None:
        err_stream = _attr_or_key(req, "err", "stderr", default=None)
    resolved_stderr = _stream(err_stream, sys.stderr)

    return LifecycleInvocation(
        action=resolved_action,
        argv=raw_argv,
        project=resolved_project,
        json_mode=bool(resolved_json),
        interactive=bool(resolved_interactive),
        dry_run=bool(resolved_dry_run),
        env=resolved_env,
        stdout=resolved_stdout,
        stderr=resolved_stderr,
    )


def build_entry_command(
    action: str,
    argv: Sequence[str] = (),
    *,
    python_executable: Optional[str] = None,
) -> list[str]:
    """Build a standalone ``python -m studio.lifecycle`` command for fallback."""

    normalized = _normalise_action(action)
    return [python_executable or sys.executable, "-m", "studio.lifecycle", normalized, *[str(a) for a in argv]]


def installer_route_flag(action: str) -> str:
    """Return the A03 route flag corresponding to a lifecycle action."""

    normalized = _normalise_action(action)
    return LIFECYCLE_ROUTE_FLAGS.get(normalized, f"--{normalized}")


def integration_contract() -> dict[str, Any]:
    """Return the machine-readable A03/A05 integration contract."""

    contract = entry_installer_contract().to_dict()
    contract.update(
        {
            "actions": list(ACTIONS),
            "aliases": dict(ACTION_ALIASES),
            "bridge_functions": [
                "run_action",
                "dispatch",
                "handle_action",
                "handle",
                "doctor",
                "run_doctor",
                "update",
                "run_update",
                "uninstall",
                "run_uninstall",
                "version",
                "rollback",
                "main",
            ],
            "module_entry": "python -m studio.lifecycle <action> [options]",
            "stdlib_only_import": True,
        }
    )
    return contract


__all__ = [
    "ACTIONS",
    "ACTION_ALIASES",
    "LifecycleInvocation",
    "build_entry_command",
    "installer_route_flag",
    "integration_contract",
    "normalize_invocation",
]
