"""Rich-powered progress reporting with a silent/no-Rich fallback."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator


class NullProgress:
    """No-op reporter used for JSON mode, pipes, tests, or missing Rich."""

    enabled = False

    def __enter__(self) -> "NullProgress":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False

    def add_task(self, description: str, total: int | None = None) -> int:
        return 0

    def update(
        self,
        task_id: int,
        *,
        advance: int = 0,
        description: str | None = None,
        completed: int | None = None,
        total: int | None = None,
    ) -> None:
        return None

    def finish_task(self, task_id: int) -> None:
        return None


class RichProgress:
    """Progress reporter backed by :mod:`rich.progress`."""

    enabled = True

    def __init__(self, console: Any | None = None) -> None:
        from rich.progress import (  # imported lazily so core use needs no Rich
            BarColumn,
            MofNCompleteColumn,
            Progress,
            SpinnerColumn,
            TaskProgressColumn,
            TextColumn,
            TimeElapsedColumn,
        )

        self._progress = Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=console,
            transient=False,
        )
        self._started = False
        self._totals: dict[int, int | None] = {}

    def __enter__(self) -> "RichProgress":
        self._progress.start()
        self._started = True
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        try:
            if self._started:
                self._progress.stop()
                self._started = False
        finally:
            self._totals.clear()
        return False

    def add_task(self, description: str, total: int | None = None) -> int:
        task_id = self._progress.add_task(description, total=total or 0)
        self._totals[task_id] = total
        return task_id

    def update(
        self,
        task_id: int,
        *,
        advance: int = 0,
        description: str | None = None,
        completed: int | None = None,
        total: int | None = None,
    ) -> None:
        kwargs: dict[str, Any] = {"advance": advance}
        if description is not None:
            kwargs["description"] = description
        if completed is not None:
            kwargs["completed"] = completed
        if total is not None:
            kwargs["total"] = total
        self._progress.update(task_id, **kwargs)

    def finish_task(self, task_id: int) -> None:
        total = self._totals.get(task_id)
        if total is not None:
            self._progress.update(task_id, completed=total)


class SimpleProgress:
    """Minimal plain-text fallback when Rich is unavailable but progress is on."""

    enabled = True

    def __init__(self) -> None:
        self._tasks: dict[int, dict[str, int | str | None]] = {}
        self._next = 1

    def __enter__(self) -> "SimpleProgress":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False

    def add_task(self, description: str, total: int | None = None) -> int:
        task_id = self._next
        self._next += 1
        self._tasks[task_id] = {
            "description": description,
            "total": total,
            "completed": 0,
        }
        return task_id

    def update(
        self,
        task_id: int,
        *,
        advance: int = 0,
        description: str | None = None,
        completed: int | None = None,
        total: int | None = None,
    ) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        if description is not None:
            task["description"] = description
        if total is not None:
            task["total"] = total
        if completed is not None:
            task["completed"] = completed
        else:
            current = int(task.get("completed") or 0)
            task["completed"] = current + max(0, advance)

    def finish_task(self, task_id: int) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        total = int(task.get("total") or task.get("completed") or 0)
        task["completed"] = total


def create_progress(
    *,
    enabled: bool = True,
    console: Any | None = None,
    force_simple: bool = False,
) -> Any:
    """Return a progress reporter context manager.

    Never raises if Rich is absent; falls back to a quiet plain reporter.
    """
    if not enabled:
        return NullProgress()
    if force_simple:
        return SimpleProgress()
    try:
        return RichProgress(console=console)
    except Exception:
        return SimpleProgress()


@contextmanager
def progress_session(
    *,
    enabled: bool = True,
    console: Any | None = None,
) -> Iterator[Any]:
    reporter = create_progress(enabled=enabled, console=console)
    with reporter as active:
        yield active
