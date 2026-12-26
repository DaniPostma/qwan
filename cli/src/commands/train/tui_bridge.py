"""Hook that connects the non-TUI train command to A18's Textual TUI.

A18 owns ``cli/src/commands/train/tui/`` exclusively.  This module never
imports it eagerly so the command still works in headless/CI environments and
before the TUI package exists.  Preferred contract for the TUI package::

    # cli/src/commands/train/tui/__init__.py
    def launch_train_tui(
        config: TrainConfig,
        *,
        runner: TrainRunner | None = None,
        history_writer: RunHistoryWriter | None = None,
        stdout=None,
        stderr=None,
        stdin=None,
    ) -> int | None: ...

The bridge also accepts ``run_tui``/``launch``/``run`` functions, an optional
``tui.app`` submodule, or a ``TrainTUI``/``TrainApp`` class with ``run()``.
Arguments are filtered through ``inspect.signature`` so older/newer TUI
signatures remain compatible.
"""

from __future__ import annotations

import inspect
import sys
from typing import Any, Callable, Dict, Optional, Tuple

from .config import TrainConfig
from .errors import NotFoundError, TrainError, UsageError


def _tui_module_name() -> str:
    package = __package__ or "commands.train"
    return f"{package}.tui"


def load_train_tui() -> Optional[Any]:
    """Return the callable/class TUI entry point, or ``None`` if absent.

    Missing ``tui`` package is treated as "TUI not installed".  Import errors
    raised from inside an existing TUI package are propagated so real bugs are
    not silently masked.
    """

    module_name = _tui_module_name()
    try:
        import importlib

        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        missing = exc.name or ""
        if missing == module_name or module_name.startswith(missing + "."):
            return None
        # A dependency of the TUI is missing: import failed for a real reason.
        raise
    candidates = [module]
    try:
        app_module = importlib.import_module(f"{module_name}.app")
        candidates.insert(0, app_module)
    except ModuleNotFoundError:
        pass
    except Exception:
        raise
    attr_names = ("launch_train_tui", "run_tui", "launch", "run_app", "run")
    for mod in candidates:
        for name in attr_names:
            target = getattr(mod, name, None)
            if callable(target) and not inspect.isclass(target):
                return target
    for mod in candidates:
        for class_name in ("TrainTUI", "TrainApp", "TrainUI", "QwanTrainApp"):
            target = getattr(mod, class_name, None)
            if inspect.isclass(target):
                return target
    return None


def is_train_tui_available() -> bool:
    try:
        return load_train_tui() is not None
    except Exception:
        return False


def _filter_kwargs(target: Any, kwargs: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    """Return (accepts_var_kwargs, filtered_kwargs) for target."""

    try:
        sig = inspect.signature(target)
    except (TypeError, ValueError):
        return False, {}
    params = sig.parameters
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if has_var_kw:
        return True, dict(kwargs)
    accepted = {
        name
        for name, p in params.items()
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return False, {k: v for k, v in kwargs.items() if k in accepted}


def _normalise_result(result: Any) -> int:
    if result is None:
        return 0
    if isinstance(result, bool):
        return 0 if result else 1
    if isinstance(result, int):
        return result
    if isinstance(result, dict):
        for key in ("exit_code", "returncode", "code"):
            if key in result and result[key] is not None:
                try:
                    return int(result[key])
                except (TypeError, ValueError):
                    pass
        return 0
    for attr in ("exit_code", "returncode"):
        value = getattr(result, attr, None)
        if isinstance(value, int):
            return value
    return 0


def launch_train_tui(
    config: TrainConfig,
    *,
    runner: Any = None,
    history_writer: Any = None,
    stdout: Any = None,
    stderr: Any = None,
    stdin: Any = None,
    dry_run: bool = False,
    argv: Optional[list] = None,
    **extra: Any,
) -> int:
    """Launch A18's Textual training UI.

    Raises ``NotFoundError`` when the TUI package/entry point is unavailable so
    the caller can fall back to the one-shot renderer; any non-zero exit code
    returned by the TUI is passed through unchanged.
    """

    entry = load_train_tui()
    if entry is None:
        raise NotFoundError(
            "training TUI is not available (cli/src/commands/train/tui missing); "
            "use --no-tui or --live",
            details={"package": _tui_module_name()},
        )
    kwargs: Dict[str, Any] = {
        "runner": runner,
        "history_writer": history_writer,
        "stdout": stdout if stdout is not None else sys.stdout,
        "stderr": stderr if stderr is not None else sys.stderr,
        "stdin": stdin if stdin is not None else sys.stdin,
        "dry_run": dry_run,
        "argv": argv,
    }
    kwargs.update(extra)
    accepts_var, filtered = _filter_kwargs(entry, kwargs)
    try:
        if inspect.isclass(entry):
            instance = entry(config, **(filtered if accepts_var else filtered))
            run_method = getattr(instance, "run", None)
            if callable(run_method):
                result = run_method()
            elif callable(instance):
                result = instance()
            else:
                result = instance
        else:
            result = entry(config, **filtered)
    except KeyboardInterrupt:
        return 130
    except TrainError:
        raise
    except Exception as exc:
        # Surface import/signature mistakes clearly without losing the traceback
        # context in programmatic usage.
        raise UsageError(f"failed to launch training TUI: {exc}") from exc
    if result is not None and hasattr(result, "run") and callable(result.run):
        result = result.run()
    return _normalise_result(result)
