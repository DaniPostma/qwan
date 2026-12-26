"""Keyframe tracks and multi-track animation timelines.

A :class:`Track` animates one property from a list of :class:`Keyframe` values
sampled at an arbitrary time.  A :class:`Timeline` owns named tracks, a
playhead, playback speed, looping, time events, and update/complete callbacks.
Both are deterministic: nothing reads a clock; callers advance them with a
delta from the frame scheduler or manual headless ticks.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .easing import EasingSpec, clamp_unit, get_easing
from .reduced_motion import ReducedMotionConfig, resolve_reduced_motion
from .tween import interpolate

__all__ = [
    "Keyframe",
    "Track",
    "TimelineEvent",
    "Timeline",
]

_ReducedSetting = ReducedMotionConfig | str | bool | Mapping[str, Any] | None


def _finite(value: float, name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def _non_negative(value: float, name: str) -> float:
    number = _finite(value, name)
    if number < 0.0:
        raise ValueError(f"{name} must be greater than or equal to 0")
    return number


@dataclass(frozen=True, slots=True)
class Keyframe:
    """One keyframe on a track.

    ``time`` is seconds from the start of the track's active duration.
    ``easing`` describes the curve from this keyframe to the next one.
    """

    time: float
    value: Any
    easing: EasingSpec = "linear"

    def __post_init__(self) -> None:
        object.__setattr__(self, "time", _non_negative(self.time, "keyframe time"))
        # Resolve eagerly so typos fail at construction instead of mid-frame.
        get_easing(self.easing)


def _coerce_keyframe(item: Any) -> Keyframe:
    if isinstance(item, Keyframe):
        return item
    if isinstance(item, (tuple, list)):
        if len(item) == 2:
            return Keyframe(time=item[0], value=item[1])
        if len(item) == 3:
            return Keyframe(time=item[0], value=item[1], easing=item[2])
    raise TypeError(
        "keyframes must be Keyframe instances or (time, value[, easing]) tuples"
    )


class Track:
    """A named-free keyframe track for one animated property."""

    def __init__(
        self,
        keyframes: Iterable[Keyframe | tuple[Any, ...]] = (),
        *,
        duration: float | None = None,
        value: Any = None,
        delay: float = 0.0,
        speed: float = 1.0,
        loop: bool = False,
        enabled: bool = True,
        name: str = "",
    ) -> None:
        self.name = str(name)
        self._keyframes: list[Keyframe] = sorted(
            (_coerce_keyframe(item) for item in keyframes),
            key=lambda keyframe: keyframe.time,
        )
        self._explicit_duration = duration is not None
        if duration is None:
            computed = self._keyframes[-1].time if self._keyframes else 0.0
        else:
            computed = _non_negative(duration, "duration")
            if self._keyframes and self._keyframes[-1].time > computed + 1e-12:
                raise ValueError("keyframe time exceeds track duration")
        self._duration = computed
        self._value = value
        self._delay = _non_negative(delay, "delay")
        self._speed = _finite(speed, "speed")
        if self._speed <= 0.0:
            raise ValueError("speed must be greater than 0")
        if not isinstance(loop, bool):
            raise TypeError("loop must be a bool")
        if not isinstance(enabled, bool):
            raise TypeError("enabled must be a bool")
        self._loop = loop
        self._enabled = enabled

    # -- properties -------------------------------------------------------

    @property
    def keyframes(self) -> tuple[Keyframe, ...]:
        return tuple(self._keyframes)

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def delay(self) -> float:
        return self._delay

    @property
    def speed(self) -> float:
        return self._speed

    @property
    def loop(self) -> bool:
        return self._loop

    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        if not isinstance(value, bool):
            raise TypeError("enabled must be a bool")
        self._enabled = value

    @property
    def end_time(self) -> float:
        """Time at which this track finishes on its parent timeline."""

        return self._delay + self._duration / self._speed

    @property
    def first_value(self) -> Any:
        if self._keyframes:
            return self._keyframes[0].value
        return self._value

    @property
    def last_value(self) -> Any:
        if self._keyframes:
            return self._keyframes[-1].value
        return self._value

    # -- editing ----------------------------------------------------------

    def add_keyframe(
        self,
        time: float,
        value: Any,
        easing: EasingSpec = "linear",
    ) -> Keyframe:
        keyframe = Keyframe(time=time, value=value, easing=easing)
        self._keyframes.append(keyframe)
        self._keyframes.sort(key=lambda item: item.time)
        if not self._explicit_duration:
            self._duration = max(self._duration, keyframe.time)
        elif keyframe.time > self._duration + 1e-12:
            # Keep the track consistent when an explicit duration was given.
            self._keyframes.remove(keyframe)
            raise ValueError("keyframe time exceeds track duration")
        return keyframe

    def set_keyframes(self, keyframes: Iterable[Keyframe | tuple[Any, ...]]) -> None:
        items = sorted(
            (_coerce_keyframe(item) for item in keyframes),
            key=lambda keyframe: keyframe.time,
        )
        if self._explicit_duration and items and items[-1].time > self._duration + 1e-12:
            raise ValueError("keyframe time exceeds track duration")
        self._keyframes = items
        if not self._explicit_duration:
            self._duration = items[-1].time if items else 0.0

    # -- sampling ---------------------------------------------------------

    def sample(self, time: float) -> Any:
        """Return the value at ``time`` seconds from track start (incl. delay).

        The track's ``delay`` and ``speed`` are applied here.  Time before the
        delay returns the first value; looped tracks wrap their active window.
        """

        timestamp = _finite(time, "time")
        if not self._enabled:
            return self.first_value
        if timestamp <= self._delay:
            return self.first_value
        if self._duration <= 0.0:
            return self.last_value
        local = (timestamp - self._delay) * self._speed
        if self._loop:
            local = local % self._duration
        else:
            local = max(0.0, min(self._duration, local))
        return self._sample_local(local)

    def _sample_local(self, local: float) -> Any:
        frames = self._keyframes
        if not frames:
            return self._value
        if local <= frames[0].time:
            return frames[0].value
        if local >= frames[-1].time:
            return frames[-1].value
        for index in range(len(frames) - 1):
            start = frames[index]
            end = frames[index + 1]
            if local <= end.time:
                span = end.time - start.time
                if span <= 0.0:
                    return end.value
                raw = clamp_unit((local - start.time) / span)
                eased = get_easing(start.easing)(raw)
                return interpolate(start.value, end.value, eased)
        return frames[-1].value

    def value_at(self, time: float) -> Any:
        """Alias for :meth:`sample`."""

        return self.sample(time)

    def is_finished(self, time: float) -> bool:
        if self._loop:
            return False
        return _finite(time, "time") >= self.end_time - 1e-12

    def sample_progress(self, time: float) -> float:
        if self._duration <= 0.0:
            return 1.0
        timestamp = _finite(time, "time")
        if timestamp <= self._delay:
            return 0.0
        local = (timestamp - self._delay) * self._speed
        if self._loop:
            return (local % self._duration) / self._duration
        return clamp_unit(local / self._duration)


@dataclass(slots=True)
class TimelineEvent:
    """A callback fired when the timeline playhead crosses ``time``."""

    time: float
    callback: Callable[[], None]
    name: str = ""
    once: bool = True
    order: int = 0
    fired: bool = False

    def __post_init__(self) -> None:
        self.time = _non_negative(self.time, "event time")
        if not callable(self.callback):
            raise TypeError("event callback must be callable")
        if not isinstance(self.once, bool):
            raise TypeError("once must be a bool")


_UpdateCallback = Callable[["Timeline"], None]


class Timeline:
    """Multi-track animation timeline with deterministic delta advancement."""

    def __init__(
        self,
        duration: float | None = None,
        *,
        loop: bool = False,
        speed: float = 1.0,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
        autoplay: bool = False,
    ) -> None:
        self._explicit_duration = duration is not None
        self._duration = 0.0 if duration is None else _non_negative(duration, "duration")
        if not isinstance(loop, bool):
            raise TypeError("loop must be a bool")
        self._loop = loop
        self._speed = _finite(speed, "speed")
        if self._speed <= 0.0:
            raise ValueError("speed must be greater than 0")
        if not isinstance(autoplay, bool):
            raise TypeError("autoplay must be a bool")

        self._reduced = resolve_reduced_motion(reduced_motion, env=env)
        self._tracks: dict[str, Track] = {}
        self._events: list[TimelineEvent] = []
        self._event_counter = 0
        self._update_callbacks: list[_UpdateCallback] = []
        self._complete_callbacks: list[_UpdateCallback] = []
        self._elapsed = 0.0
        self._playing = False
        self._completed = False
        self._completion_notified = False
        if autoplay:
            self.play()

    # -- properties -------------------------------------------------------

    @property
    def reduced(self) -> bool:
        return self._reduced

    @property
    def loop(self) -> bool:
        return self._loop

    @loop.setter
    def loop(self, value: bool) -> None:
        if not isinstance(value, bool):
            raise TypeError("loop must be a bool")
        self._loop = value

    @property
    def speed(self) -> float:
        return self._speed

    @speed.setter
    def speed(self, value: float) -> None:
        number = _finite(value, "speed")
        if number <= 0.0:
            raise ValueError("speed must be greater than 0")
        self._speed = number

    @property
    def elapsed(self) -> float:
        return self._elapsed

    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def completed(self) -> bool:
        return self._completed

    @property
    def done(self) -> bool:
        return self._completed

    @property
    def duration(self) -> float:
        if self._explicit_duration:
            return self._duration
        if not self._tracks:
            return 0.0
        return max(track.end_time for track in self._tracks.values())

    @property
    def progress(self) -> float:
        total = self.duration
        if total <= 0.0:
            return 1.0
        return clamp_unit(self._elapsed / total)

    @property
    def track_names(self) -> tuple[str, ...]:
        return tuple(self._tracks.keys())

    @property
    def tracks(self) -> Mapping[str, Track]:
        return dict(self._tracks)

    @property
    def events(self) -> tuple[TimelineEvent, ...]:
        return tuple(self._events)

    # -- track management -------------------------------------------------

    def add_track(self, name: str, track: Track) -> Track:
        """Register a :class:`Track` under ``name``."""

        if not isinstance(name, str) or not name:
            raise ValueError("track name must be a non-empty string")
        if not isinstance(track, Track):
            raise TypeError("track must be a Track instance")
        if not track.name:
            track.name = name
        self._tracks[name] = track
        return track

    def track(self, name: str, keyframes: Iterable[Keyframe | tuple[Any, ...]] = (), **kwargs: Any) -> Track:
        """Create and register a track in one call."""

        track = Track(keyframes=keyframes, name=name, **kwargs)
        return self.add_track(name, track)

    def get_track(self, name: str) -> Track | None:
        return self._tracks.get(name)

    def remove_track(self, name: str) -> bool:
        return self._tracks.pop(name, None) is not None

    def clear_tracks(self) -> None:
        self._tracks.clear()

    # -- events and callbacks --------------------------------------------

    def add_event(
        self,
        time: float,
        callback: Callable[[], None],
        *,
        name: str = "",
        once: bool = True,
    ) -> TimelineEvent:
        """Add a time event fired when the playhead crosses ``time``."""

        event = TimelineEvent(
            time=time,
            callback=callback,
            name=name,
            once=once,
            order=self._event_counter,
        )
        self._event_counter += 1
        self._events.append(event)
        self._events.sort(key=lambda item: (item.time, item.order))
        return event

    def remove_event(self, event: TimelineEvent) -> bool:
        try:
            self._events.remove(event)
        except ValueError:
            return False
        return True

    def on_update(self, callback: _UpdateCallback) -> _UpdateCallback:
        if not callable(callback):
            raise TypeError("callback must be callable")
        if callback not in self._update_callbacks:
            self._update_callbacks.append(callback)
        return callback

    def on_complete(self, callback: _UpdateCallback) -> _UpdateCallback:
        if not callable(callback):
            raise TypeError("callback must be callable")
        if callback not in self._complete_callbacks:
            self._complete_callbacks.append(callback)
        return callback

    def remove_update_listener(self, callback: _UpdateCallback) -> bool:
        try:
            self._update_callbacks.remove(callback)
        except ValueError:
            return False
        return True

    def remove_complete_listener(self, callback: _UpdateCallback) -> bool:
        try:
            self._complete_callbacks.remove(callback)
        except ValueError:
            return False
        return True

    # -- sampling ---------------------------------------------------------

    def value(self, name: str) -> Any:
        track = self._tracks.get(name)
        if track is None:
            raise KeyError(f"unknown track {name!r}")
        return track.sample(self._elapsed)

    def sample(self, name: str, time: float) -> Any:
        track = self._tracks.get(name)
        if track is None:
            raise KeyError(f"unknown track {name!r}")
        return track.sample(time)

    def values(self) -> dict[str, Any]:
        return {name: track.sample(self._elapsed) for name, track in self._tracks.items()}

    # -- transport --------------------------------------------------------

    def play(self) -> "Timeline":
        """Start or resume playback; reduced motion completes immediately."""

        if self._completed:
            self.reset()
        self._playing = True
        if self._reduced:
            self.finish()
        return self

    def pause(self) -> None:
        self._playing = False

    def stop(self) -> None:
        """Pause and rewind to the start."""

        self._playing = False
        self.reset()

    def reset(self) -> None:
        self._elapsed = 0.0
        self._completed = False
        self._completion_notified = False
        self._playing = False
        for event in self._events:
            event.fired = False

    def seek(self, seconds: float) -> float:
        """Move the playhead without firing events or callbacks."""

        total = self.duration
        target = max(0.0, min(total, _non_negative(seconds, "seconds")))
        self._elapsed = target
        self._completed = (not self._loop) and target >= total - 1e-12 and total >= 0.0
        if self._completed:
            self._playing = False
        for event in self._events:
            event.fired = event.time <= target and event.once
        return target

    def finish(self) -> None:
        """Jump to the end, notify listeners, and stop playback."""

        total = self.duration
        self._elapsed = total
        self._playing = False
        self._completed = True
        for event in self._events:
            event.fired = event.once
        self._notify_update()
        self._notify_complete()

    def advance(self, dt: float) -> bool:
        """Advance by ``dt`` seconds.  Returns ``True`` if playback moved."""

        delta = _non_negative(dt, "dt")
        if not self._playing or self._completed:
            return False
        if self._reduced:
            self.finish()
            return True
        total = self.duration
        if total <= 0.0:
            self._elapsed = 0.0
            self._fire_events(0.0, 0.0, include_start=True)
            self._completed = True
            self._playing = False
            self._notify_update()
            self._notify_complete()
            return True

        scaled = delta * self._speed
        if scaled <= 0.0:
            return False
        previous = self._elapsed
        raw = previous + scaled
        if self._loop:
            if raw >= total:
                loops = int(raw // total)
                # Fire crossings on the tail of the first cycle and head of the
                # final cycle; intermediate cycles have no visible state change.
                self._fire_events(previous, total)
                for _ in range(max(0, loops - 1)):
                    for event in self._events:
                        if event.once:
                            event.fired = False
                if loops > 1:
                    self._fire_events(0.0, 0.0, include_start=True)
                self._elapsed = raw % total
                self._fire_events(0.0, self._elapsed, include_start=True)
            else:
                self._elapsed = raw
                self._fire_events(previous, self._elapsed)
            self._notify_update()
            return True

        new_time = min(total, raw)
        self._elapsed = new_time
        self._fire_events(previous, new_time, include_start=True)
        self._notify_update()
        if raw >= total - 1e-12:
            self._completed = True
            self._playing = False
            self._notify_complete()
        return True

    def update(self, dt: float) -> bool:
        """Alias for :meth:`advance`."""

        return self.advance(dt)

    def __call__(self, dt: float) -> bool:
        """Allow a timeline to be registered directly as a frame callback."""

        return self.advance(dt)

    # -- internals --------------------------------------------------------

    def _fire_events(self, start: float, end: float, *, include_start: bool = False) -> None:
        if end < start:
            return
        for event in tuple(self._events):
            if event.once and event.fired:
                continue
            crossed = start < event.time <= end
            at_zero = (
                include_start
                and event.time == 0.0
                and start == 0.0
                and end >= 0.0
            )
            if crossed or at_zero:
                event.fired = True
                event.callback()

    def _notify_update(self) -> None:
        for callback in tuple(self._update_callbacks):
            callback(self)

    def _notify_complete(self) -> None:
        if self._completion_notified:
            return
        self._completion_notified = True
        for callback in tuple(self._complete_callbacks):
            callback(self)
