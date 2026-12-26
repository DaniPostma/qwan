"""Live status hooks for running jobs and watcher events.

These small callback registries let the Textual view, standalone CLI and host
Studio shell observe job state transitions and filesystem changes without
depending on a particular UI framework or event loop.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Optional, Sequence

from .models import ACTIVE_JOB_STATES, JobStatus
from .watcher import WatchEvent


@dataclass(frozen=True)
class JobTransition:
    """A change in one job's normalized state."""

    job_id: str
    old_status: Optional[str]
    new_status: str
    job: JobStatus

    @property
    def started(self) -> bool:
        return self.old_status not in ACTIVE_JOB_STATES and self.new_status in ACTIVE_JOB_STATES

    @property
    def finished(self) -> bool:
        return self.new_status not in ACTIVE_JOB_STATES

    def to_dict(self) -> dict[str, object]:
        return {
            "job_id": self.job_id,
            "old_status": self.old_status,
            "new_status": self.new_status,
            "job": self.job.to_dict(),
        }


JobListener = Callable[[JobTransition], None]
JobsListener = Callable[[tuple[JobStatus, ...]], None]
WatchListener = Callable[[Sequence[WatchEvent]], None]


class JobStatusHooks:
    """Track jobs across refreshes and notify registered listeners.

    Listeners are isolated: an exception in one callback is recorded and does
    not prevent the remaining listeners or the refresh from completing.
    """

    def __init__(self, initial: Iterable[JobStatus] = ()) -> None:
        self._jobs: dict[str, JobStatus] = {job.id: job for job in initial}
        self._job_listeners: list[JobListener] = []
        self._jobs_listeners: list[JobsListener] = []
        self.errors: list[str] = []

    @property
    def jobs(self) -> tuple[JobStatus, ...]:
        return tuple(self._jobs.values())

    @property
    def active(self) -> tuple[JobStatus, ...]:
        return tuple(job for job in self._jobs.values() if job.is_active)

    def add_listener(self, callback: JobListener) -> Callable[[], None]:
        self._job_listeners.append(callback)

        def _remove() -> None:
            try:
                self._job_listeners.remove(callback)
            except ValueError:
                pass

        return _remove

    def add_jobs_listener(self, callback: JobsListener) -> Callable[[], None]:
        self._jobs_listeners.append(callback)

        def _remove() -> None:
            try:
                self._jobs_listeners.remove(callback)
            except ValueError:
                pass

        return _remove

    on_change = add_listener
    on_jobs = add_jobs_listener

    def current(self, job_id: str) -> Optional[JobStatus]:
        return self._jobs.get(job_id)

    def update(self, jobs: Sequence[JobStatus]) -> list[JobTransition]:
        incoming = {job.id: job for job in jobs}
        transitions: list[JobTransition] = []
        for job_id, job in incoming.items():
            previous = self._jobs.get(job_id)
            old_status = previous.status if previous is not None else None
            if previous is None or previous.status != job.status:
                transitions.append(
                    JobTransition(
                        job_id=job_id,
                        old_status=old_status,
                        new_status=job.status,
                        job=job,
                    )
                )
        self._jobs = incoming
        for transition in transitions:
            for listener in list(self._job_listeners):
                try:
                    listener(transition)
                except Exception as exc:  # noqa: BLE001 - isolate UI callbacks
                    self.errors.append(f"job listener failed: {type(exc).__name__}: {exc}")
        snapshot = tuple(incoming.values())
        for listener in list(self._jobs_listeners):
            try:
                listener(snapshot)
            except Exception as exc:  # noqa: BLE001
                self.errors.append(f"jobs listener failed: {type(exc).__name__}: {exc}")
        return transitions

    def notify(self, job: JobStatus) -> None:
        """Notify listeners about a single externally produced job update."""

        self.update(list(self._jobs.values()) + [job])

    def clear(self) -> None:
        self.update(())


class WatchHooks:
    """Optional bridge from :class:`PollingFileWatcher` events to callbacks."""

    def __init__(self) -> None:
        self._listeners: list[WatchListener] = []
        self.errors: list[str] = []
        self.pending: list[WatchEvent] = []

    def add_listener(self, callback: WatchListener) -> Callable[[], None]:
        self._listeners.append(callback)

        def _remove() -> None:
            try:
                self._listeners.remove(callback)
            except ValueError:
                pass

        return _remove

    on_change = add_listener

    def handle(self, events: Sequence[WatchEvent]) -> None:
        if not events:
            return
        self.pending = list(events)
        for listener in list(self._listeners):
            try:
                listener(events)
            except Exception as exc:  # noqa: BLE001
                self.errors.append(f"watch listener failed: {type(exc).__name__}: {exc}")


__all__ = [
    "JobListener",
    "JobStatusHooks",
    "JobTransition",
    "JobsListener",
    "WatchHooks",
    "WatchListener",
]
