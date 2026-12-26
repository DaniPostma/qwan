"""Live data binding hooks for streaming studio widgets.

Widgets that consume live data (sparkline, bar chart, gauge, table, tree,
list, progress, toast, diff, code) accept either a plain value or a binding
object.  A binding is any object with ``subscribe(callback)`` returning an
unsubscribe callable; :class:`DataBinding` is the batteries-included
implementation.  Callbacks are invoked synchronously when ``set``/``update``
is called, which keeps the widget library usable from Rich scripts, Textual
apps, or a test harness without an event loop.

The hub is intentionally tiny and dependency-free.  It never performs I/O,
spawning, or background scheduling; the host application decides when to
push data and when to repaint.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional


Subscriber = Callable[[Any], None]


class DataBinding:
    """Observable value container with subscribe/unsubscribe semantics."""

    def __init__(self, value: Any = None, *, name: str = "") -> None:
        self._value = value
        self._subscribers: List[Subscriber] = []
        self.name = name
        self.version = 0

    @property
    def value(self) -> Any:
        return self._value

    def get(self) -> Any:
        return self._value

    def set(self, value: Any, *, force: bool = False) -> Any:
        """Replace the bound value and notify subscribers.

        Equal values are ignored unless ``force`` is true, mirroring a
        streaming source that re-sends identical snapshots.
        """
        if not force:
            try:
                if value == self._value:
                    return self._value
            except Exception:
                pass
        self._value = value
        self.version += 1
        self._notify()
        return self._value

    def update(self, transform: Callable[[Any], Any]) -> Any:
        """Apply ``transform`` to the current value and notify."""
        return self.set(transform(self._value), force=True)

    def push(self, chunk: Any) -> Any:
        """Append ``chunk`` when the current value is a list, else set it."""
        if isinstance(self._value, list):
            new_value = [*self._value, chunk]
        elif isinstance(self._value, str):
            new_value = self._value + str(chunk)
        else:
            new_value = chunk
        return self.set(new_value, force=True)

    def subscribe(self, callback: Subscriber, *, emit_immediately: bool = False) -> Callable[[], None]:
        if not callable(callback):
            raise TypeError("callback must be callable")
        self._subscribers.append(callback)
        if emit_immediately:
            callback(self._value)
        token = callback

        def unsubscribe() -> None:
            try:
                self._subscribers.remove(token)
            except ValueError:
                pass

        return unsubscribe

    def unsubscribe(self, callback: Subscriber) -> None:
        try:
            self._subscribers.remove(callback)
        except ValueError:
            pass

    def clear_subscribers(self) -> None:
        self._subscribers.clear()

    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def _notify(self) -> None:
        for callback in list(self._subscribers):
            try:
                callback(self._value)
            except Exception:
                # A broken consumer must not stop other widgets receiving data.
                continue


class BindingHub:
    """Named collection of :class:`DataBinding` channels."""

    def __init__(self) -> None:
        self._channels: Dict[str, DataBinding] = {}

    def channel(self, name: str, default: Any = None) -> DataBinding:
        key = str(name)
        binding = self._channels.get(key)
        if binding is None:
            binding = DataBinding(default, name=key)
            self._channels[key] = binding
        return binding

    def bind(self, name: str, callback: Subscriber, *, default: Any = None) -> Callable[[], None]:
        return self.channel(name, default).subscribe(callback, emit_immediately=True)

    def publish(self, name: str, value: Any) -> Any:
        return self.channel(name).set(value)

    def remove(self, name: str) -> None:
        self._channels.pop(str(name), None)

    def names(self) -> List[str]:
        return sorted(self._channels)

    def close(self) -> None:
        for binding in self._channels.values():
            binding.clear_subscribers()
        self._channels.clear()

    def __contains__(self, name: object) -> bool:
        return str(name) in self._channels


def subscribe(binding: Any, callback: Subscriber, *, emit_immediately: bool = False) -> Callable[[], None]:
    """Subscribe to a binding-like object and always return an unsubscribe.

    Accepts :class:`DataBinding`, objects with ``subscribe``, and objects with
    ``add_listener``/``on_change``.  When the object has no callback API the
    callback is invoked once with the current value and a no-op detach is
    returned.
    """
    if binding is None:
        return lambda: None
    if isinstance(binding, DataBinding):
        return binding.subscribe(callback, emit_immediately=emit_immediately)
    for attr in ("subscribe", "add_listener", "on_change", "listen"):
        method = getattr(binding, attr, None)
        if callable(method):
            try:
                result = method(callback)
            except TypeError:
                try:
                    result = method(callback, emit_immediately=emit_immediately)
                except Exception:
                    continue
            if callable(result):
                return result
            return lambda: None
            # Reached only if method returned non-callable; detach best-effort.
    for attr in ("unsubscribe", "remove_listener", "off"):
        detach = getattr(binding, attr, None)
        if callable(detach):
            return lambda: detach(callback)
    if hasattr(binding, "value") or hasattr(binding, "get"):
        try:
            callback(binding.value if hasattr(binding, "value") else binding.get())
        except Exception:
            pass
    return lambda: None


@dataclass
class BindingRecord:
    """Bookkeeping for one widget-to-binding attachment."""

    source: Any
    unsubscribe: Callable[[], None] = field(default_factory=lambda: (lambda: None))
    label: str = ""

    def close(self) -> None:
        try:
            self.unsubscribe()
        except Exception:
            pass


__all__ = [
    "BindingHub",
    "BindingRecord",
    "DataBinding",
    "Subscriber",
    "subscribe",
]
