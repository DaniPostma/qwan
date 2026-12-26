"""Bridge from the global entry point to ``studio.lifecycle`` (A05) and the
``qwan`` CLI fallback.

Integration contract (read-only for A03; implemented by A05 in
``cli/src/studio/lifecycle/``):

* Importable package ``studio.lifecycle``.
* Preferred generic dispatch entry: ``run_action(action, ...)``,
  ``dispatch(action, ...)`` or ``handle_action(action, ...)``.
* Or action-specific functions: ``doctor`` / ``run_doctor``,
  ``update`` / ``run_update``, ``uninstall`` / ``run_uninstall``.
* A handler may accept any subset of these keyword arguments (matched by
  :mod:`inspect`): ``request``, ``action``, ``project``, ``project_path``,
  ``argv``, ``args``, ``options``, ``json_mode``, ``interactive``, ``stream``,
  ``out``, ``err``, ``dry_run``.  ``argv``/``args`` is the list of arguments
  after the route flag.
* Return value: ``None`` (success), ``int`` exit code, ``bool`` success,
  an object with ``exit_code`` or ``ok``, or ``(exit_code, message)``.
* A handler may raise an exception with an ``exit_code`` attribute; it is
  mapped to a normalized :class:`StudioError`.

When the lifecycle package or an action handler is absent (or raises
``NotImplementedError``), the bridge returns ``None`` and the entry point uses
its graceful fallback:

* ``update``: run ``qwan update ...`` or the installer script;
* ``uninstall``: run ``qwan uninstall ...``, ``scripts/uninstall/uninstall.sh``
  or ``scripts/install/install.sh --uninstall``;
* ``doctor``: the entry point's built-in environment diagnostics.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence, TextIO

from .errors import (
    EXIT_BACKEND,
    EXIT_CANCELLED,
    EXIT_FAILED,
    EXIT_NOT_FOUND,
    EXIT_PERMISSION,
    EXIT_USAGE,
    StudioError,
)


@dataclass
class LifecycleRequest:
    """Transport object passed to lifecycle handlers."""

    action: str
    project: Optional[str] = None
    argv: list[str] = field(default_factory=list)
    json_mode: bool = False
    interactive: bool = True
    dry_run: bool = False
    env: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "project": self.project,
            "argv": list(self.argv),
            "json_mode": self.json_mode,
            "interactive": self.interactive,
            "dry_run": self.dry_run,
        }


def _lifecycle_module() -> Any:
    try:
        spec = importlib.util.find_spec("studio.lifecycle")
    except Exception:
        return None
    if spec is None:
        return None
    try:
        return importlib.import_module("studio.lifecycle")
    except ImportError:
        return None
    except Exception:
        return None


def _candidate_functions(module: Any, action: str) -> list[tuple[str, Callable[..., Any]]]:
    names: list[str] = []
    if action == "doctor":
        names = ["run_action", "dispatch", "handle_action", "handle", "doctor", "run_doctor"]
    elif action == "update":
        names = ["run_action", "dispatch", "handle_action", "handle", "update", "run_update"]
    elif action == "uninstall":
        names = ["run_action", "dispatch", "handle_action", "handle", "uninstall", "run_uninstall"]
    else:
        names = ["run_action", "dispatch", "handle_action", "handle", action]
    names.append("main")
    found: list[tuple[str, Callable[..., Any]]] = []
    for name in names:
        candidate = getattr(module, name, None)
        if candidate is None or not callable(candidate):
            continue
        found.append((name, candidate))
    return found


def _mapping_for(request: LifecycleRequest, stream: Optional[TextIO]) -> dict[str, Any]:
    out = stream if stream is not None else sys.stdout
    return {
        "request": request,
        "req": request,
        "action": request.action,
        "name": request.action,
        "project": request.project,
        "project_path": request.project,
        "argv": list(request.argv),
        "args": list(request.argv),
        "options": request,
        "json_mode": request.json_mode,
        "interactive": request.interactive,
        "dry_run": request.dry_run,
        "stream": out,
        "out": out,
        "err": sys.stderr,
    }


def _invoke(fn: Callable[..., Any], request: LifecycleRequest, stream: Optional[TextIO]) -> Any:
    values = _mapping_for(request, stream)
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(request)
    positional: list[Any] = []
    keyword: dict[str, Any] = {}
    accepted: set[str] = set()
    accepts_var_kw = False
    for name, param in signature.parameters.items():
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            accepts_var_kw = True
            continue
        if param.kind is inspect.Parameter.VAR_POSITIONAL:
            continue
        if name in values:
            value = values[name]
        elif name in ("action_name", "route"):
            value = request.action
        elif param.default is not inspect.Parameter.empty:
            continue
        elif name in ("path", "project_dir"):
            value = request.project
        else:
            continue
        accepted.add(name)
        if param.kind is inspect.Parameter.POSITIONAL_ONLY:
            positional.append(value)
        else:
            keyword[name] = value
    if accepts_var_kw:
        for key, value in values.items():
            if key not in keyword and key not in accepted:
                keyword[key] = value
    return fn(*positional, **keyword)


def _interpret_result(result: Any) -> int:
    if result is None:
        return 0
    if isinstance(result, bool):
        return 0 if result else EXIT_FAILED
    if isinstance(result, int):
        return result
    if isinstance(result, tuple) and result:
        first = result[0]
        if isinstance(first, bool):
            return 0 if first else EXIT_FAILED
        if isinstance(first, int):
            return first
    exit_code = getattr(result, "exit_code", None)
    if isinstance(exit_code, int):
        return exit_code
    ok = getattr(result, "ok", None)
    if isinstance(ok, bool):
        return 0 if ok else EXIT_FAILED
    return 0


def delegate(
    action: str,
    *,
    project: Optional[str] = None,
    argv: Sequence[str] = (),
    json_mode: bool = False,
    interactive: bool = True,
    stream: Optional[TextIO] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[int]:
    """Try to handle *action* via ``studio.lifecycle``.

    Returns an exit code when handled, or ``None`` when the lifecycle package
    or action handler is unavailable (the caller should use its fallback).
    """

    module = _lifecycle_module()
    if module is None:
        return None
    request = LifecycleRequest(
        action=action,
        project=project,
        argv=list(argv),
        json_mode=json_mode,
        interactive=interactive,
        dry_run="--dry-run" in argv or "-n" in argv,
        env=dict(os.environ if env is None else env),
    )
    candidates = _candidate_functions(module, action)
    if not candidates:
        return None
    for name, fn in candidates:
        try:
            if name == "main":
                # A module-level CLI main expects the route as its first token.
                saved = request.argv
                request.argv = [action, *saved]
                try:
                    result = _invoke(fn, request, stream)
                finally:
                    request.argv = saved
            else:
                result = _invoke(fn, request, stream)
        except NotImplementedError:
            continue
        except SystemExit as exc:
            code = exc.code
            if code is None:
                return 0
            if isinstance(code, int):
                return code
            try:
                sys.stderr.write(f"{code}\n")
            except OSError:
                pass
            return EXIT_FAILED
        except KeyboardInterrupt:
            raise
        except StudioError:
            raise
        except ImportError:
            # Lifecycle optional dependency missing: fall back gracefully.
            continue
        except Exception as exc:
            if isinstance(exc, ModuleNotFoundError):
                continue
            exit_code = getattr(exc, "exit_code", None)
            if isinstance(exit_code, int):
                raise StudioError(
                    "E_LIFECYCLE",
                    str(exc) or f"lifecycle {action} failed",
                    exit_code,
                ) from exc
            raise StudioError(
                "E_LIFECYCLE",
                f"lifecycle {action} failed: {exc}",
                EXIT_FAILED,
                hints=("Re-run with QWAN_DEBUG=1 for a traceback",),
            ) from exc
        return _interpret_result(result)
    return None


def _repo_root() -> Optional[Path]:
    try:
        # cli/src/studio/entry/lifecycle_bridge.py -> repo root.
        candidate = Path(__file__).resolve().parents[4]
        if (candidate / "VERSION").is_file() and (candidate / "scripts").is_dir():
            return candidate
    except Exception:
        pass
    return None


def _first_existing(candidates: Sequence[Path]) -> Optional[Path]:
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _installer_script(env: Mapping[str, str]) -> Optional[Path]:
    candidates: list[Path] = []
    explicit = env.get("QWAN_INSTALLER", "").strip()
    if explicit:
        candidates.append(Path(explicit).expanduser())
    root = env.get("QWAN_REPO_ROOT", "").strip()
    if root:
        candidates.append(Path(root).expanduser() / "scripts" / "install" / "install.sh")
    repo = _repo_root()
    if repo is not None:
        candidates.append(repo / "scripts" / "install" / "install.sh")
    data_dir = env.get("QWAN_DATA_DIR", "").strip()
    if data_dir:
        candidates.append(Path(data_dir).expanduser() / "install.sh")
    return _first_existing(candidates)


def _uninstaller_script(env: Mapping[str, str]) -> Optional[Path]:
    candidates: list[Path] = []
    explicit = env.get("QWAN_UNINSTALLER", "").strip()
    if explicit:
        candidates.append(Path(explicit).expanduser())
    root = env.get("QWAN_REPO_ROOT", "").strip()
    if root:
        candidates.append(Path(root).expanduser() / "scripts" / "uninstall" / "uninstall.sh")
    repo = _repo_root()
    if repo is not None:
        candidates.append(repo / "scripts" / "uninstall" / "uninstall.sh")
    return _first_existing(candidates)


def _qwan_command(env: Mapping[str, str]) -> Optional[list[str]]:
    found = shutil.which("qwan", path=env.get("PATH"))
    if found:
        return [found]
    try:
        if importlib.util.find_spec("qwan_cli") is not None:
            return [sys.executable, "-m", "qwan_cli"]
    except Exception:
        pass
    return None


def _run_subprocess(command: Sequence[str], *, env: Mapping[str, str]) -> int:
    timeout_raw = str(env.get("QWAN_STUDIO_TIMEOUT", "") or "").strip()
    timeout: Optional[float] = None
    if timeout_raw:
        try:
            timeout = float(timeout_raw)
            if timeout <= 0:
                timeout = None
        except ValueError:
            timeout = None
    try:
        completed = subprocess.run(list(command), env=dict(env), timeout=timeout)
    except FileNotFoundError as exc:
        raise StudioError(
            "E_BACKEND_UNAVAILABLE",
            f"backend command not found: {command[0]}",
            EXIT_BACKEND,
            hints=("Install the QWAN CLI or ensure it is on PATH",),
        ) from exc
    except PermissionError as exc:
        raise StudioError(
            "E_PERMISSION",
            f"cannot execute backend command: {command[0]}",
            EXIT_PERMISSION,
            hints=("Check execute permissions on the QWAN CLI/installer",),
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise StudioError(
            "E_TIMEOUT",
            f"backend command timed out after {timeout:g}s",
            EXIT_CANCELLED,
            hints=("Increase QWAN_STUDIO_TIMEOUT or re-run the command",),
        ) from exc
    except OSError as exc:
        raise StudioError(
            "E_BACKEND_UNAVAILABLE",
            f"failed to run backend command: {exc}",
            EXIT_BACKEND,
        ) from exc
    return int(completed.returncode)


def fallback_action(
    action: str,
    argv: Sequence[str],
    *,
    env: Optional[Mapping[str, str]] = None,
) -> int:
    """Run the non-lifecycle fallback for ``update``/``uninstall``."""

    source = dict(os.environ if env is None else env)
    args = list(argv)

    if action == "update":
        command = _qwan_command(source)
        if command is not None:
            return _run_subprocess([*command, "update", *args], env=source)
        installer = _installer_script(source)
        if installer is not None:
            return _run_subprocess(["sh", str(installer), *args], env=source)
        raise StudioError(
            "E_BACKEND_UNAVAILABLE",
            "no lifecycle updater or qwan CLI is available",
            EXIT_BACKEND,
            hints=(
                "Install the QWAN CLI so 'qwan update' is on PATH, or run the installer manually",
                "Set QWAN_INSTALLER to an install.sh path to use the script fallback",
            ),
        )

    if action == "uninstall":
        command = _qwan_command(source)
        if command is not None:
            return _run_subprocess([*command, "uninstall", *args], env=source)
        uninstaller = _uninstaller_script(source)
        if uninstaller is not None:
            return _run_subprocess(["sh", str(uninstaller), *args], env=source)
        installer = _installer_script(source)
        if installer is not None:
            return _run_subprocess(["sh", str(installer), "--uninstall", *args], env=source)
        raise StudioError(
            "E_BACKEND_UNAVAILABLE",
            "no lifecycle uninstaller or qwan CLI is available",
            EXIT_BACKEND,
            hints=(
                "Install the QWAN CLI so 'qwan uninstall' is on PATH, or run the installer with --uninstall",
                "Set QWAN_UNINSTALLER to an uninstall.sh path to use the script fallback",
            ),
        )

    raise StudioError(
        "E_USAGE",
        f"unknown lifecycle action: {action}",
        EXIT_USAGE,
    )


__all__ = [
    "LifecycleRequest",
    "delegate",
    "fallback_action",
]
