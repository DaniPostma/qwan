"""Run-control hook contracts for start / pause / resume / stop / load.

A real trainer (or the studio shell bridge) implements any subset of these
methods. Hooks are intentionally optional: the store calls a hook only when the
attribute exists and is callable, and raised exceptions are surfaced as a
dashboard notice instead of crashing the TUI.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Protocol, runtime_checkable


@runtime_checkable
class TrainControlHooks(Protocol):
    def start(self, run_id: str, config: Any) -> Any: ...
    def pause(self, run_id: str) -> Any: ...
    def resume(self, run_id: str) -> Any: ...
    def stop(self, run_id: str) -> Any: ...
    def load_checkpoint(self, run_id: str, checkpoint_id: str) -> Any: ...
    def snapshot(self, payload: dict[str, Any], path: str | None) -> Any: ...


class CallbackHooks:
    """Adapter turning plain callables into the hook contract.

    Example::

        hooks = CallbackHooks(
            start=lambda run_id, config: trainer.start(),
            pause=lambda run_id: trainer.pause(),
            stop=lambda run_id: trainer.stop(),
        )
    """

    def __init__(
        self,
        *,
        start: Callable[..., Any] | None = None,
        pause: Callable[..., Any] | None = None,
        resume: Callable[..., Any] | None = None,
        stop: Callable[..., Any] | None = None,
        load_checkpoint: Callable[..., Any] | None = None,
        snapshot: Callable[..., Any] | None = None,
    ) -> None:
        self._start = start
        self._pause = pause
        self._resume = resume
        self._stop = stop
        self._load_checkpoint = load_checkpoint
        self._snapshot = snapshot

    def start(self, run_id: str, config: Any) -> Any:
        if self._start is None:
            return None
        return self._start(run_id, config)

    def pause(self, run_id: str) -> Any:
        if self._pause is None:
            return None
        return self._pause(run_id)

    def resume(self, run_id: str) -> Any:
        if self._resume is None:
            return None
        return self._resume(run_id)

    def stop(self, run_id: str) -> Any:
        if self._stop is None:
            return None
        return self._stop(run_id)

    def load_checkpoint(self, run_id: str, checkpoint_id: str) -> Any:
        if self._load_checkpoint is None:
            return None
        return self._load_checkpoint(run_id, checkpoint_id)

    def snapshot(self, payload: dict[str, Any], path: str | None) -> Any:
        if self._snapshot is None:
            return None
        return self._snapshot(payload, path)


class CompositeHooks:
    """Fan out hook calls to several hook objects in order."""

    def __init__(self, hooks: Iterable[Any]) -> None:
        self._hooks = [hook for hook in hooks if hook is not None]

    def __bool__(self) -> bool:
        return bool(self._hooks)

    def add(self, hook: Any) -> None:
        if hook is not None:
            self._hooks.append(hook)

    def _call(self, name: str, *args: Any) -> list[Any]:
        results: list[Any] = []
        for hook in list(self._hooks):
            fn = getattr(hook, name, None)
            if callable(fn):
                results.append(fn(*args))
        return results

    def start(self, run_id: str, config: Any) -> list[Any]:
        return self._call("start", run_id, config)

    def pause(self, run_id: str) -> list[Any]:
        return self._call("pause", run_id)

    def resume(self, run_id: str) -> list[Any]:
        return self._call("resume", run_id)

    def stop(self, run_id: str) -> list[Any]:
        return self._call("stop", run_id)

    def load_checkpoint(self, run_id: str, checkpoint_id: str) -> list[Any]:
        return self._call("load_checkpoint", run_id, checkpoint_id)

    def snapshot(self, payload: dict[str, Any], path: str | None) -> list[Any]:
        return self._call("snapshot", payload, path)


def dispatch_hook(hooks: Any, name: str, *args: Any) -> Any:
    """Call an optional hook method, returning its result or None."""
    if hooks is None:
        return None
    if isinstance(hooks, (list, tuple)):
        hooks = CompositeHooks(hooks)
    fn = getattr(hooks, name, None)
    if callable(fn):
        return fn(*args)
    return None
