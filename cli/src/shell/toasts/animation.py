"""Animation tracks and reduced-motion handling for toasts."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterable

from .models import ToastPhase


@dataclass(frozen=True)
class MotionSpec:
    """Timing and geometry for toast enter/exit transitions."""

    enter_duration: float = 0.14
    exit_duration: float = 0.10
    slide_offset: int = 2
    fade: bool = True
    slide: bool = True

    def duration_for(self, phase: ToastPhase) -> float:
        if phase == ToastPhase.ENTERING:
            return max(0.0, float(self.enter_duration))
        if phase == ToastPhase.EXITING:
            return max(0.0, float(self.exit_duration))
        return 0.0


@dataclass
class AnimationTrack:
    """A snapshot of one toast's animation progress."""

    toast_id: str
    phase: ToastPhase
    started_at: float
    duration: float
    progress: float
    opacity: float
    offset_x: int
    offset_y: int
    spec: MotionSpec

    @property
    def finished(self) -> bool:
        return self.phase in (ToastPhase.VISIBLE, ToastPhase.DONE) or (
            self.progress >= 1.0
        )

    @property
    def active(self) -> bool:
        return self.phase in (ToastPhase.ENTERING, ToastPhase.EXITING) and (
            self.progress < 1.0
        )


@dataclass
class _TrackState:
    toast_id: str
    phase: ToastPhase
    started_at: float
    duration: float
    spec: MotionSpec


def _ease_out_cubic(t: float) -> float:
    clamped = min(1.0, max(0.0, t))
    return 1.0 - (1.0 - clamped) ** 3


def _ease_in_cubic(t: float) -> float:
    clamped = min(1.0, max(0.0, t))
    return clamped**3


def detect_reduced_motion(override: bool | None = None) -> bool:
    """Return True when motion should be suppressed.

    Order of precedence: explicit override, ``QWAN_REDUCED_MOTION`` /
    ``NO_MOTION`` / ``REDUCED_MOTION`` environment variables, ``TERM=dumb``,
    and finally the optional ``design.motion`` helper if available.
    """

    if override is not None:
        return bool(override)
    for var in ("QWAN_REDUCED_MOTION", "REDUCED_MOTION", "NO_MOTION"):
        value = os.environ.get(var)
        if value is not None:
            return value.strip().lower() not in ("", "0", "false", "no", "off")
    if os.environ.get("TERM", "").strip().lower() == "dumb":
        return True
    try:
        motion = __import__("design.motion", fromlist=["*"])
    except Exception:
        return False
    for attr in (
        "prefers_reduced_motion",
        "reduced_motion_enabled",
        "is_reduced_motion",
        "reduced_motion",
    ):
        candidate = getattr(motion, attr, None)
        try:
            if callable(candidate):
                candidate = candidate()
        except Exception:
            continue
        if isinstance(candidate, bool):
            return candidate
    return False


class MotionController:
    """Tracks enter/exit animations for visible toasts.

    The controller is deliberately clock-injected and does not schedule its
    own timers; ``ToastManager.tick`` drives it.  When reduced motion is
    active, or animations are disabled, durations collapse to zero and tracks
    complete immediately.
    """

    def __init__(
        self,
        spec: MotionSpec,
        *,
        enabled: bool = True,
        reduced_motion: bool = False,
    ) -> None:
        self.spec = spec
        self.enabled = bool(enabled)
        self.reduced_motion = bool(reduced_motion)
        self._tracks: dict[tuple[str, ToastPhase], _TrackState] = {}

    @property
    def motion_active(self) -> bool:
        return self.enabled and not self.reduced_motion

    def effective_spec(self) -> MotionSpec:
        if not self.motion_active:
            return MotionSpec(
                enter_duration=0.0,
                exit_duration=0.0,
                slide_offset=0,
                fade=False,
                slide=False,
            )
        return self.spec

    def begin(self, toast_id: str, phase: ToastPhase, now: float) -> AnimationTrack:
        spec = self.effective_spec()
        duration = spec.duration_for(phase)
        if not self.motion_active or duration <= 0.0:
            return AnimationTrack(
                toast_id=toast_id,
                phase=phase,
                started_at=now,
                duration=0.0,
                progress=1.0,
                opacity=1.0,
                offset_x=0,
                offset_y=0,
                spec=spec,
            )
        self._tracks[(toast_id, phase)] = _TrackState(
            toast_id=toast_id,
            phase=phase,
            started_at=now,
            duration=duration,
            spec=spec,
        )
        return self._snapshot(self._tracks[(toast_id, phase)], now)

    def begin_enter(self, toast_id: str, now: float) -> AnimationTrack:
        self.cancel(toast_id, ToastPhase.EXITING)
        return self.begin(toast_id, ToastPhase.ENTERING, now)

    def begin_exit(self, toast_id: str, now: float) -> AnimationTrack:
        self.cancel(toast_id, ToastPhase.ENTERING)
        return self.begin(toast_id, ToastPhase.EXITING, now)

    def cancel(self, toast_id: str, phase: ToastPhase | None = None) -> None:
        if phase is None:
            for key in [k for k in self._tracks if k[0] == toast_id]:
                del self._tracks[key]
            return
        self._tracks.pop((toast_id, phase), None)

    def cancel_all(self) -> None:
        self._tracks.clear()

    def track_for(
        self, toast_id: str, phase: ToastPhase | None = None
    ) -> AnimationTrack | None:
        if phase is not None:
            state = self._tracks.get((toast_id, phase))
            return None if state is None else self._snapshot(state, state.started_at)
        for candidate in (ToastPhase.EXITING, ToastPhase.ENTERING):
            state = self._tracks.get((toast_id, candidate))
            if state is not None:
                return self._snapshot(state, state.started_at)
        return None

    def active_tracks(self) -> list[AnimationTrack]:
        now = max((s.started_at for s in self._tracks.values()), default=0.0)
        return [self._snapshot(state, now) for state in self._tracks.values()]

    def has_active(self) -> bool:
        return bool(self._tracks)

    def advance(self, now: float) -> list[AnimationTrack]:
        """Advance all tracks to ``now`` and return finished snapshots.

        Finished tracks are removed; callers can use the returned snapshots
        to emit completion events.
        """

        finished: list[AnimationTrack] = []
        for key in list(self._tracks.keys()):
            state = self._tracks[key]
            snapshot = self._snapshot(state, now)
            if snapshot.progress >= 1.0:
                finished.append(snapshot)
                del self._tracks[key]
        return finished

    def snapshots(self, now: float) -> list[AnimationTrack]:
        return [self._snapshot(state, now) for state in self._tracks.values()]

    def _snapshot(self, state: _TrackState, now: float) -> AnimationTrack:
        elapsed = max(0.0, now - state.started_at)
        if state.duration <= 0.0:
            progress = 1.0
        else:
            progress = min(1.0, elapsed / state.duration)
        if state.phase == ToastPhase.ENTERING:
            eased = _ease_out_cubic(progress)
            remaining = 1.0 - eased
            opacity = 1.0 if not state.spec.fade else eased
            offset_x = (
                int(round(state.spec.slide_offset * remaining))
                if state.spec.slide
                else 0
            )
            offset_y = 0
            phase = ToastPhase.ENTERING if progress < 1.0 else ToastPhase.VISIBLE
        elif state.phase == ToastPhase.EXITING:
            eased = _ease_in_cubic(progress)
            opacity = 1.0 if not state.spec.fade else 1.0 - eased
            offset_x = (
                int(round(state.spec.slide_offset * eased))
                if state.spec.slide
                else 0
            )
            offset_y = 0
            phase = ToastPhase.EXITING if progress < 1.0 else ToastPhase.DONE
        else:
            opacity = 1.0
            offset_x = 0
            offset_y = 0
            phase = state.phase
        return AnimationTrack(
            toast_id=state.toast_id,
            phase=phase,
            started_at=state.started_at,
            duration=state.duration,
            progress=progress,
            opacity=max(0.0, min(1.0, opacity)),
            offset_x=offset_x,
            offset_y=offset_y,
            spec=state.spec,
        )


__all__ = [
    "AnimationTrack",
    "MotionController",
    "MotionSpec",
    "detect_reduced_motion",
]
