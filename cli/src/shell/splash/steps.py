"""Boot step model and deterministic boot sequence state machine.

The splash package owns the *presentation* of boot progress.  Real work
(loading config, theme, models, runtime) is performed by the caller; this
module models the steps, tracks their state, supports instant completion for
reduced-motion/static mode, and records explicit failures.  It has no
terminal, Rich, or Textual dependency.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Sequence


class StepStatus(str, Enum):
    """Lifecycle status of a single boot step."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True)
class StepSpec:
    """Declarative description of one boot step."""

    id: str
    label: str
    detail: str = ""
    duration: float = 0.28
    icon: str = ""


@dataclass(frozen=True)
class StepView:
    """Immutable snapshot of one step, safe to hand to renderers."""

    id: str
    label: str
    detail: str
    duration: float
    status: StepStatus
    progress: float
    elapsed: float
    error: str | None = None


@dataclass(frozen=True)
class BootSnapshot:
    """Immutable snapshot of the entire boot sequence."""

    steps: tuple[StepView, ...]
    progress: float
    elapsed: float
    total: float
    active_id: str | None
    active_label: str
    completed: bool
    skipped: bool
    skipped_reason: str | None
    failed: bool
    error: str | None


@dataclass(frozen=True)
class SplashResult:
    """Outcome returned by the standalone renderer and the Textual screen."""

    completed: bool
    skipped: bool = False
    skipped_reason: str | None = None
    elapsed: float = 0.0
    action: str = "continue"
    error: str | None = None
    failed: bool = False

    @property
    def restored(self) -> bool:
        return self.action == "restore"

    @property
    def finished(self) -> bool:
        return self.completed or self.skipped or self.failed

    @property
    def skipped_by_key(self) -> bool:
        return self.skipped_reason in ("key", "any_key")

    @property
    def skipped_by_ctrl_c(self) -> bool:
        return self.skipped_reason in ("ctrl_c", "ctrl-c", "sigint")


DEFAULT_STEPS: tuple[StepSpec, ...] = (
    StepSpec(
        id="config",
        label="Loading configuration",
        detail="workspace settings and profile",
        duration=0.26,
        icon="config",
    ),
    StepSpec(
        id="theme",
        label="Loading theme",
        detail="palette, glyphs and colour depth",
        duration=0.22,
        icon="theme",
    ),
    StepSpec(
        id="models",
        label="Loading models",
        detail="qbin v2 model banks",
        duration=0.32,
        icon="models",
    ),
    StepSpec(
        id="runtime",
        label="Starting runtime",
        detail="local C++ inference engine",
        duration=0.26,
        icon="runtime",
    ),
)

DEFAULT_STEP_IDS: tuple[str, ...] = ("config", "theme", "models", "runtime")


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else value


@dataclass
class _StepState:
    spec: StepSpec
    status: StepStatus = StepStatus.PENDING
    elapsed: float = 0.0
    error: str | None = None

    @property
    def duration(self) -> float:
        return max(0.0, float(self.spec.duration))

    @property
    def progress(self) -> float:
        if self.status in (StepStatus.DONE, StepStatus.SKIPPED):
            return 1.0
        if self.status == StepStatus.PENDING:
            return 0.0
        if self.duration <= 0.0:
            return 1.0 if self.status == StepStatus.DONE else 0.0
        return _clamp01(self.elapsed / self.duration)


class BootSequence:
    """Deterministic, clock-injected boot sequence.

    Time advances only through :meth:`update` (or :meth:`finish_immediately`),
    which makes the sequence trivially testable and lets Textual and Rich
    drive it with their own frame clocks.
    """

    def __init__(
        self,
        steps: Iterable[StepSpec] | None = None,
        *,
        duration_scale: float = 1.0,
        auto_start: bool = False,
    ) -> None:
        specs = tuple(steps) if steps is not None else DEFAULT_STEPS
        if not specs:
            specs = DEFAULT_STEPS
        try:
            scale = float(duration_scale)
        except (TypeError, ValueError):
            scale = 1.0
        self.duration_scale = max(0.0, min(scale, 20.0))
        self._steps: list[_StepState] = []
        for spec in specs:
            scaled = max(0.0, float(spec.duration)) * self.duration_scale
            self._steps.append(
                _StepState(
                    spec=StepSpec(
                        id=spec.id,
                        label=spec.label,
                        detail=spec.detail,
                        duration=scaled,
                        icon=spec.icon,
                    )
                )
            )
        self._elapsed = 0.0
        self._started = False
        self._completed = False
        self._skipped = False
        self._skipped_reason: str | None = None
        self._failed = False
        self._error: str | None = None
        if auto_start:
            self.start()

    # ------------------------------------------------------------------ setup
    def start(self) -> None:
        """Begin the sequence at t=0."""
        if self._started:
            return
        self._started = True
        self._refresh()

    @property
    def started(self) -> bool:
        return self._started

    @property
    def total_duration(self) -> float:
        return sum(step.duration for step in self._steps)

    @property
    def elapsed(self) -> float:
        return self._elapsed

    @property
    def completed(self) -> bool:
        return self._completed

    @property
    def skipped(self) -> bool:
        return self._skipped

    @property
    def failed(self) -> bool:
        return self._failed

    @property
    def step_ids(self) -> tuple[str, ...]:
        return tuple(step.spec.id for step in self._steps)

    # ---------------------------------------------------------------- control
    def update(self, dt: float) -> BootSnapshot:
        """Advance the sequence by ``dt`` seconds and return a snapshot."""
        if not self._started:
            self.start()
        if self._completed:
            return self.snapshot()
        try:
            delta = max(0.0, float(dt))
        except (TypeError, ValueError):
            delta = 0.0
        self._elapsed += delta
        self._refresh()
        return self.snapshot()

    def tick(self, dt: float) -> BootSnapshot:
        """Alias for :meth:`update` (kept for callers that prefer ``tick``)."""
        return self.update(dt)

    def finish_immediately(self) -> BootSnapshot:
        """Mark every remaining step done instantly (static / reduced motion)."""
        self._started = True
        for step in self._steps:
            if step.status in (StepStatus.PENDING, StepStatus.RUNNING):
                step.status = StepStatus.DONE
                step.elapsed = step.duration
        self._elapsed = self.total_duration
        self._completed = True
        return self.snapshot()

    # Alias used by static renderers.
    complete_now = finish_immediately

    def skip(self, reason: str = "key", *, mark_done: bool = False) -> BootSnapshot:
        """Abort the remaining boot time.

        Running and pending steps become ``SKIPPED`` unless ``mark_done`` is
        true, in which case the running step is treated as completed and
        pending steps are skipped (useful when the caller already performed
        the work).
        """
        self._started = True
        for step in self._steps:
            if step.status == StepStatus.RUNNING:
                step.status = StepStatus.DONE if mark_done else StepStatus.SKIPPED
                step.elapsed = step.duration if mark_done else step.elapsed
            elif step.status == StepStatus.PENDING:
                step.status = StepStatus.SKIPPED
        self._elapsed = self.total_duration
        self._skipped = True
        self._skipped_reason = reason
        self._completed = True
        return self.snapshot()

    def finish(self) -> BootSnapshot:
        """Complete the sequence normally, marking pending work done."""
        self._started = True
        for step in self._steps:
            if step.status in (StepStatus.PENDING, StepStatus.RUNNING):
                step.status = StepStatus.DONE
                step.elapsed = step.duration
        self._elapsed = self.total_duration
        self._completed = True
        return self.snapshot()

    def fail(self, step_id: str | None = None, message: str = "startup failed") -> BootSnapshot:
        """Record a failure on the running (or named) step and stop booting."""
        self._started = True
        target: _StepState | None = None
        if step_id is not None:
            for step in self._steps:
                if step.spec.id == step_id:
                    target = step
                    break
        if target is None:
            target = next(
                (step for step in self._steps if step.status == StepStatus.RUNNING),
                None,
            )
        if target is None:
            target = next(
                (step for step in self._steps if step.status == StepStatus.PENDING),
                None,
            )
        if target is not None:
            target.status = StepStatus.FAILED
            target.error = message
        for step in self._steps:
            if step.status in (StepStatus.PENDING, StepStatus.RUNNING):
                step.status = StepStatus.SKIPPED
        self._failed = True
        self._error = message
        self._completed = True
        self._elapsed = self.total_duration
        return self.snapshot()

    def set_step(self, step_id: str, status: StepStatus, *, error: str | None = None) -> None:
        """Explicitly set an individual step status (event-driven integration)."""
        for step in self._steps:
            if step.spec.id == step_id:
                step.status = status
                step.error = error
                if status == StepStatus.DONE:
                    step.elapsed = step.duration
                break
        self._refresh()

    # --------------------------------------------------------------- internals
    def _refresh(self) -> None:
        remaining = self._elapsed
        for step in self._steps:
            if step.status in (StepStatus.DONE, StepStatus.SKIPPED, StepStatus.FAILED):
                continue
            duration = step.duration
            if duration <= 0.0:
                step.status = StepStatus.DONE
                step.elapsed = 0.0
                continue
            if remaining >= duration:
                step.status = StepStatus.DONE
                step.elapsed = duration
                remaining -= duration
            elif remaining > 0.0 or step.status == StepStatus.RUNNING:
                step.status = StepStatus.RUNNING
                step.elapsed = max(0.0, min(remaining, duration))
                remaining = 0.0
            else:
                if step.status == StepStatus.PENDING:
                    # First pending step starts running even with zero delta.
                    step.status = StepStatus.RUNNING
                    step.elapsed = 0.0
                break
        if self._failed:
            return
        if all(step.status in (StepStatus.DONE, StepStatus.SKIPPED) for step in self._steps):
            self._completed = True
            self._elapsed = min(self._elapsed, self.total_duration)

    def snapshot(self) -> BootSnapshot:
        views: list[StepView] = []
        weighted = 0.0
        total = 0.0
        active_id: str | None = None
        active_label = ""
        for step in self._steps:
            progress = step.progress
            duration = step.duration
            views.append(
                StepView(
                    id=step.spec.id,
                    label=step.spec.label,
                    detail=step.spec.detail,
                    duration=duration,
                    status=step.status,
                    progress=progress,
                    elapsed=step.elapsed,
                    error=step.error,
                )
            )
            total += duration
            weighted += duration * progress
            if active_id is None and step.status == StepStatus.RUNNING:
                active_id = step.spec.id
                active_label = step.spec.label
        progress = 1.0 if total <= 0.0 and self._completed else (
            _clamp01(weighted / total) if total > 0.0 else 0.0
        )
        if self._completed and not self._skipped and not self._failed:
            progress = 1.0
        return BootSnapshot(
            steps=tuple(views),
            progress=progress,
            elapsed=self._elapsed,
            total=total,
            active_id=active_id,
            active_label=active_label,
            completed=self._completed,
            skipped=self._skipped,
            skipped_reason=self._skipped_reason,
            failed=self._failed,
            error=self._error,
        )


def specs_from_config(items: Sequence[object] | None) -> tuple[StepSpec, ...]:
    """Normalise user-supplied step definitions from config.

    Accepts mappings with ``id``/``label``/``detail``/``duration`` keys or
    plain strings (used as both id and label).  Invalid entries fall back to
    :data:`DEFAULT_STEPS` so a bad config never breaks startup.
    """
    if not items:
        return DEFAULT_STEPS
    result: list[StepSpec] = []
    defaults = {spec.id: spec for spec in DEFAULT_STEPS}
    for item in items:
        if isinstance(item, StepSpec):
            result.append(item)
            continue
        if isinstance(item, str) and item.strip():
            key = item.strip()
            base = defaults.get(key)
            result.append(
                base
                if base is not None
                else StepSpec(id=key, label=key.replace("_", " ").title(), duration=0.25)
            )
            continue
        if isinstance(item, dict):
            raw_id = str(item.get("id") or item.get("key") or item.get("label") or "").strip()
            if not raw_id:
                continue
            base = defaults.get(raw_id)
            label = str(item.get("label") or (base.label if base else raw_id.title()))
            detail = str(item.get("detail") or (base.detail if base else ""))
            icon = str(item.get("icon") or (base.icon if base else ""))
            raw_duration = item.get("duration", base.duration if base else 0.25)
            try:
                duration = max(0.0, float(raw_duration))
            except (TypeError, ValueError):
                duration = base.duration if base else 0.25
            result.append(
                StepSpec(id=raw_id, label=label, detail=detail, duration=duration, icon=icon)
            )
    return tuple(result) if result else DEFAULT_STEPS
