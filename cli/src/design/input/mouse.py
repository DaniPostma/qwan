"""Mouse event model, rectangular regions, hit testing and gesture synthesis."""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Iterable, Mapping

from .keys import Modifiers

__all__ = [
    "MouseButton",
    "MouseAction",
    "MouseEvent",
    "Rect",
    "Region",
    "RegionMap",
    "GestureConfig",
    "MouseGestureRecognizer",
]


class MouseButton(str, Enum):
    LEFT = "left"
    RIGHT = "right"
    MIDDLE = "middle"
    NONE = "none"

    @classmethod
    def coerce(cls, value: "MouseButton | str | int | None") -> "MouseButton":
        if value is None:
            return cls.LEFT
        if isinstance(value, cls):
            return value
        if isinstance(value, int) and not isinstance(value, bool):
            return {1: cls.LEFT, 2: cls.MIDDLE, 3: cls.RIGHT}.get(value, cls.LEFT)
        text = str(value).strip().lower()
        try:
            return cls(text)
        except ValueError as exc:
            raise ValueError(f"unknown mouse button: {value!r}") from exc


class MouseAction(str, Enum):
    PRESS = "press"
    RELEASE = "release"
    CLICK = "click"
    DOUBLE_CLICK = "double_click"
    RIGHT_CLICK = "right_click"
    DRAG = "drag"
    MOVE = "move"
    SCROLL_UP = "scroll_up"
    SCROLL_DOWN = "scroll_down"


@dataclass(frozen=True)
class MouseEvent:
    """Framework-independent mouse event in screen cell coordinates."""

    action: MouseAction
    x: int
    y: int
    button: MouseButton = MouseButton.LEFT
    modifiers: Modifiers = Modifiers.NONE
    delta_x: int = 0
    delta_y: int = 0
    click_count: int = 1
    region_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.action, MouseAction):
            if isinstance(self.action, str):
                try:
                    object.__setattr__(self, "action", MouseAction(self.action.lower()))
                except ValueError as exc:
                    raise ValueError(f"unknown mouse action: {self.action!r}") from exc
            else:
                raise TypeError("MouseEvent.action must be a MouseAction")
        object.__setattr__(self, "button", MouseButton.coerce(self.button))
        if not isinstance(self.modifiers, Modifiers):
            object.__setattr__(self, "modifiers", Modifiers(int(self.modifiers)))
        for attr in ("x", "y", "delta_x", "delta_y"):
            value = getattr(self, attr)
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"MouseEvent.{attr} must be an int")
        if self.x < 0 or self.y < 0:
            raise ValueError("MouseEvent coordinates must be non-negative")
        if self.click_count < 1:
            raise ValueError("MouseEvent.click_count must be >= 1")
        if self.region_id is not None and not isinstance(self.region_id, str):
            object.__setattr__(self, "region_id", str(self.region_id))

    # Constructors -------------------------------------------------------
    @classmethod
    def press(
        cls,
        x: int,
        y: int,
        button: MouseButton | str = MouseButton.LEFT,
        modifiers: Modifiers = Modifiers.NONE,
        *,
        region_id: str | None = None,
    ) -> "MouseEvent":
        return cls(MouseAction.PRESS, x, y, MouseButton.coerce(button), modifiers, region_id=region_id)

    @classmethod
    def release(
        cls,
        x: int,
        y: int,
        button: MouseButton | str = MouseButton.LEFT,
        modifiers: Modifiers = Modifiers.NONE,
        *,
        region_id: str | None = None,
    ) -> "MouseEvent":
        return cls(MouseAction.RELEASE, x, y, MouseButton.coerce(button), modifiers, region_id=region_id)

    @classmethod
    def click(
        cls,
        x: int,
        y: int,
        button: MouseButton | str = MouseButton.LEFT,
        modifiers: Modifiers = Modifiers.NONE,
        *,
        click_count: int = 1,
        region_id: str | None = None,
    ) -> "MouseEvent":
        btn = MouseButton.coerce(button)
        if btn is MouseButton.RIGHT:
            action = MouseAction.RIGHT_CLICK
        elif click_count >= 2:
            action = MouseAction.DOUBLE_CLICK
        else:
            action = MouseAction.CLICK
        return cls(
            action,
            x,
            y,
            btn,
            modifiers,
            click_count=click_count,
            region_id=region_id,
        )

    @classmethod
    def double_click(
        cls,
        x: int,
        y: int,
        button: MouseButton | str = MouseButton.LEFT,
        modifiers: Modifiers = Modifiers.NONE,
        *,
        region_id: str | None = None,
    ) -> "MouseEvent":
        return cls.click(
            x,
            y,
            button,
            modifiers,
            click_count=2,
            region_id=region_id,
        )

    @classmethod
    def right_click(
        cls,
        x: int,
        y: int,
        modifiers: Modifiers = Modifiers.NONE,
        *,
        region_id: str | None = None,
    ) -> "MouseEvent":
        return cls(
            MouseAction.RIGHT_CLICK,
            x,
            y,
            MouseButton.RIGHT,
            modifiers,
            region_id=region_id,
        )

    @classmethod
    def drag(
        cls,
        x: int,
        y: int,
        *,
        button: MouseButton | str = MouseButton.LEFT,
        modifiers: Modifiers = Modifiers.NONE,
        delta_x: int = 0,
        delta_y: int = 0,
        region_id: str | None = None,
    ) -> "MouseEvent":
        return cls(
            MouseAction.DRAG,
            x,
            y,
            MouseButton.coerce(button),
            modifiers,
            delta_x=delta_x,
            delta_y=delta_y,
            region_id=region_id,
        )

    @classmethod
    def move(
        cls,
        x: int,
        y: int,
        modifiers: Modifiers = Modifiers.NONE,
        *,
        region_id: str | None = None,
    ) -> "MouseEvent":
        return cls(MouseAction.MOVE, x, y, MouseButton.NONE, modifiers, region_id=region_id)

    @classmethod
    def scroll(
        cls,
        x: int,
        y: int,
        delta_y: int = 0,
        *,
        delta_x: int = 0,
        modifiers: Modifiers = Modifiers.NONE,
        region_id: str | None = None,
    ) -> "MouseEvent":
        """Wheel event: positive ``delta_y`` scrolls down, negative up."""

        if delta_y == 0 and delta_x == 0:
            raise ValueError("scroll event requires a non-zero delta")
        if delta_y > 0 or (delta_y == 0 and delta_x > 0):
            action = MouseAction.SCROLL_DOWN
        else:
            action = MouseAction.SCROLL_UP
        return cls(
            action,
            x,
            y,
            MouseButton.NONE,
            modifiers,
            delta_x=delta_x,
            delta_y=delta_y,
            region_id=region_id,
        )

    @classmethod
    def scroll_up(
        cls,
        x: int,
        y: int,
        *,
        amount: int = 1,
        modifiers: Modifiers = Modifiers.NONE,
        region_id: str | None = None,
    ) -> "MouseEvent":
        return cls.scroll(x, y, -abs(amount), modifiers=modifiers, region_id=region_id)

    @classmethod
    def scroll_down(
        cls,
        x: int,
        y: int,
        *,
        amount: int = 1,
        modifiers: Modifiers = Modifiers.NONE,
        region_id: str | None = None,
    ) -> "MouseEvent":
        return cls.scroll(x, y, abs(amount), modifiers=modifiers, region_id=region_id)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "MouseEvent":
        mods = data.get("modifiers", 0)
        if isinstance(mods, str):
            from .keys import parse_modifier_string

            mods = parse_modifier_string(mods)
        return cls(
            action=data["action"],
            x=int(data["x"]),
            y=int(data["y"]),
            button=data.get("button", MouseButton.LEFT),
            modifiers=Modifiers(int(mods)),
            delta_x=int(data.get("delta_x", 0)),
            delta_y=int(data.get("delta_y", 0)),
            click_count=int(data.get("click_count", 1)),
            region_id=data.get("region_id"),
        )

    # Properties ---------------------------------------------------------
    @property
    def position(self) -> tuple[int, int]:
        return (self.x, self.y)

    @property
    def is_press(self) -> bool:
        return self.action is MouseAction.PRESS

    @property
    def is_release(self) -> bool:
        return self.action is MouseAction.RELEASE

    @property
    def is_click(self) -> bool:
        return self.action is MouseAction.CLICK

    @property
    def is_double_click(self) -> bool:
        return self.action is MouseAction.DOUBLE_CLICK

    @property
    def is_right_click(self) -> bool:
        return self.action is MouseAction.RIGHT_CLICK

    @property
    def is_drag(self) -> bool:
        return self.action is MouseAction.DRAG

    @property
    def is_scroll(self) -> bool:
        return self.action in (MouseAction.SCROLL_UP, MouseAction.SCROLL_DOWN)

    @property
    def is_move(self) -> bool:
        return self.action is MouseAction.MOVE

    @property
    def scroll_amount(self) -> int:
        if self.action is MouseAction.SCROLL_DOWN:
            return abs(self.delta_y or 1)
        if self.action is MouseAction.SCROLL_UP:
            return -abs(self.delta_y or 1)
        return 0

    def with_region(self, region_id: str | None) -> "MouseEvent":
        return replace(self, region_id=region_id)

    def relative_to(self, rect: "Rect") -> tuple[int, int]:
        """Return coordinates local to *rect* (may be outside its bounds)."""

        return (self.x - rect.x, self.y - rect.y)

    def inside(self, rect: "Rect") -> bool:
        return rect.contains(self.x, self.y)

    def to_mapping(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "x": self.x,
            "y": self.y,
            "button": self.button.value,
            "modifiers": int(self.modifiers),
            "delta_x": self.delta_x,
            "delta_y": self.delta_y,
            "click_count": self.click_count,
            "region_id": self.region_id,
        }


@dataclass(frozen=True)
class Rect:
    """Half-open rectangular region of terminal cells: ``[x, x+w) x [y, y+h)``."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        for attr in ("x", "y", "width", "height"):
            value = getattr(self, attr)
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"Rect.{attr} must be an int")
        if self.width < 0 or self.height < 0:
            raise ValueError("Rect width and height must be >= 0")

    @classmethod
    def from_edges(cls, left: int, top: int, right: int, bottom: int) -> "Rect":
        if right < left or bottom < top:
            raise ValueError("Rect edges must satisfy right >= left and bottom >= top")
        return cls(left, top, right - left, bottom - top)

    @property
    def left(self) -> int:
        return self.x

    @property
    def top(self) -> int:
        return self.y

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    def contains(self, x: int, y: int) -> bool:
        return (
            self.width > 0
            and self.height > 0
            and self.x <= x < self.right
            and self.y <= y < self.bottom
        )

    def contains_point(self, point: tuple[int, int]) -> bool:
        return self.contains(point[0], point[1])

    def contains_rect(self, other: "Rect") -> bool:
        if other.width == 0 or other.height == 0:
            return False
        return (
            other.x >= self.x
            and other.y >= self.y
            and other.right <= self.right
            and other.bottom <= self.bottom
        )

    def intersects(self, other: "Rect") -> bool:
        if self.width == 0 or self.height == 0 or other.width == 0 or other.height == 0:
            return False
        return (
            self.x < other.right
            and other.x < self.right
            and self.y < other.bottom
            and other.y < self.bottom
        )

    def intersection(self, other: "Rect") -> "Rect | None":
        if not self.intersects(other):
            return None
        left = max(self.x, other.x)
        top = max(self.y, other.y)
        right = min(self.right, other.right)
        bottom = min(self.bottom, other.bottom)
        return Rect(left, top, right - left, bottom - top)

    def inset(self, dx: int, dy: int | None = None) -> "Rect":
        if dy is None:
            dy = dx
        width = self.width - 2 * dx
        height = self.height - 2 * dy
        if width <= 0 or height <= 0:
            return Rect(self.x + min(dx, self.width // 2), self.y + min(dy, self.height // 2), 0, 0)
        return Rect(self.x + dx, self.y + dy, width, height)

    def expand(self, dx: int, dy: int | None = None) -> "Rect":
        if dy is None:
            dy = dx
        return Rect(self.x - dx, self.y - dy, self.width + 2 * dx, self.height + 2 * dy)

    def translate(self, dx: int, dy: int) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.width, self.height)

    def clamp(self, bounds: "Rect") -> "Rect":
        clipped = self.intersection(bounds)
        return clipped if clipped is not None else Rect(bounds.x, bounds.y, 0, 0)

    def to_local(self, x: int, y: int) -> tuple[int, int]:
        return (x - self.x, y - self.y)

    def __contains__(self, point: object) -> bool:
        if isinstance(point, tuple) and len(point) == 2:
            return self.contains(int(point[0]), int(point[1]))
        return False

    def to_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.width, self.height)


@dataclass(frozen=True)
class Region:
    """A named mouse-interactive rectangle on the screen."""

    id: str
    rect: Rect
    z: int = 0
    enabled: bool = True
    accepts_mouse: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict, compare=False, hash=False)

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("Region.id must be a non-empty string")
        if not isinstance(self.rect, Rect):
            raise TypeError("Region.rect must be a Rect")
        if not isinstance(self.metadata, Mapping):
            raise TypeError("Region.metadata must be a mapping")

    def contains(self, x: int, y: int) -> bool:
        return self.enabled and self.accepts_mouse and self.rect.contains(x, y)

    def local_point(self, event: MouseEvent) -> tuple[int, int]:
        return self.rect.to_local(event.x, event.y)


class RegionMap:
    """Layered region registry with topmost hit testing and drag capture."""

    def __init__(self) -> None:
        self._regions: dict[str, Region] = {}
        self._orders: dict[str, int] = {}
        self._next_order = 0
        self._captured_id: str | None = None

    def add_region(
        self,
        region: Region | str,
        rect: Rect | tuple[int, int, int, int] | None = None,
        *,
        z: int = 0,
        enabled: bool = True,
        accepts_mouse: bool = True,
        metadata: Mapping[str, Any] | None = None,
    ) -> Region:
        if isinstance(region, str):
            if rect is None:
                raise ValueError("RegionMap.add_region(id, rect) requires a rect")
            if isinstance(rect, tuple):
                rect = Rect(*rect)
            if not isinstance(rect, Rect):
                raise TypeError("rect must be a Rect or (x, y, width, height) tuple")
            region_obj = Region(
                id=region,
                rect=rect,
                z=z,
                enabled=enabled,
                accepts_mouse=accepts_mouse,
                metadata=metadata or {},
            )
        elif isinstance(region, Region):
            if rect is not None:
                raise ValueError("do not pass rect together with a Region")
            region_obj = region
        else:
            raise TypeError("expected a Region or region id string")
        if region_obj.id not in self._regions:
            self._orders[region_obj.id] = self._next_order
            self._next_order += 1
        self._regions[region_obj.id] = region_obj
        return region_obj

    # Shorter alias for call sites.
    add = add_region

    def remove_region(self, region_id: str) -> Region | None:
        if self._captured_id == region_id:
            self._captured_id = None
        self._orders.pop(region_id, None)
        return self._regions.pop(region_id, None)

    remove = remove_region

    def clear(self) -> None:
        self._regions.clear()
        self._orders.clear()
        self._next_order = 0
        self._captured_id = None

    def get(self, region_id: str) -> Region | None:
        return self._regions.get(region_id)

    def __contains__(self, region_id: object) -> bool:
        return region_id in self._regions

    def __len__(self) -> int:
        return len(self._regions)

    def regions(self, *, top_down: bool = True) -> tuple[Region, ...]:
        ordered = sorted(
            self._regions.values(),
            key=lambda r: (r.z, self._orders.get(r.id, 0)),
            reverse=top_down,
        )
        return tuple(ordered)

    def update_region(
        self,
        region_id: str,
        rect: Rect | tuple[int, int, int, int] | None = None,
        **changes: Any,
    ) -> Region:
        existing = self._regions.get(region_id)
        if existing is None:
            raise KeyError(f"unknown region: {region_id!r}")
        updates: dict[str, Any] = dict(changes)
        if rect is not None:
            updates["rect"] = Rect(*rect) if isinstance(rect, tuple) else rect
        updated = replace(existing, **updates)
        self._regions[region_id] = updated
        return updated

    def move_region(self, region_id: str, x: int, y: int, width: int | None = None, height: int | None = None) -> Region:
        existing = self._regions.get(region_id)
        if existing is None:
            raise KeyError(f"unknown region: {region_id!r}")
        rect = Rect(
            x,
            y,
            existing.rect.width if width is None else width,
            existing.rect.height if height is None else height,
        )
        return self.update_region(region_id, rect=rect)

    def set_enabled(self, region_id: str, enabled: bool) -> None:
        self.update_region(region_id, enabled=bool(enabled))

    # Capture (used for drags leaving the pressed region) -----------------
    @property
    def captured_id(self) -> str | None:
        return self._captured_id

    def capture(self, region_id: str | None) -> None:
        if region_id is None:
            self._captured_id = None
            return
        if region_id not in self._regions:
            raise KeyError(f"unknown region: {region_id!r}")
        self._captured_id = region_id

    def release_capture(self) -> None:
        self._captured_id = None

    # Hit testing --------------------------------------------------------
    def hit_test(self, x: int, y: int, *, accept: Callable[[Region], bool] | None = None) -> Region | None:
        for region in self.regions(top_down=True):
            if not region.contains(x, y):
                continue
            if accept is not None and not accept(region):
                continue
            return region
        return None

    def hit_test_point(self, point: tuple[int, int], *, accept: Callable[[Region], bool] | None = None) -> Region | None:
        return self.hit_test(point[0], point[1], accept=accept)

    def hit_test_event(
        self,
        event: MouseEvent,
        *,
        use_capture: bool = True,
        accept: Callable[[Region], bool] | None = None,
    ) -> Region | None:
        """Find the region for *event*, honouring explicit ``region_id``/capture."""

        if event.region_id is not None:
            explicit = self._regions.get(event.region_id)
            if explicit is not None and explicit.enabled and explicit.accepts_mouse:
                if accept is None or accept(explicit):
                    return explicit
        if use_capture and self._captured_id is not None and event.action is MouseAction.DRAG:
            captured = self._regions.get(self._captured_id)
            if captured is not None and captured.enabled and captured.accepts_mouse:
                if accept is None or accept(captured):
                    return captured
        return self.hit_test(event.x, event.y, accept=accept)

    def hit_path(self, x: int, y: int) -> tuple[Region, ...]:
        """All enabled mouse regions under (x, y), topmost first."""

        return tuple(
            region
            for region in self.regions(top_down=True)
            if region.contains(x, y)
        )

    def annotate(self, event: MouseEvent, *, use_capture: bool = True) -> MouseEvent:
        region = self.hit_test_event(event, use_capture=use_capture)
        return event.with_region(region.id if region is not None else None)


@dataclass(frozen=True)
class GestureConfig:
    """Thresholds for click/double-click/drag recognition."""

    double_click_seconds: float = 0.4
    click_distance: int = 1
    drag_threshold: int = 1

    def __post_init__(self) -> None:
        if self.double_click_seconds < 0:
            raise ValueError("double_click_seconds must be >= 0")
        if self.click_distance < 0 or self.drag_threshold < 0:
            raise ValueError("distance thresholds must be >= 0")


@dataclass
class _PressState:
    x: int
    y: int
    button: MouseButton
    time: float
    dragging: bool = False
    last_x: int = 0
    last_y: int = 0
    region_id: str | None = None


class MouseGestureRecognizer:
    """Turn raw press/move/release/wheel events into high-level mouse events.

    Feed raw events with :meth:`feed`; it returns zero or more semantic events
    (click, double-click, right-click, drag, scroll, move).  An optional
    :class:`RegionMap` annotates emitted events with the hit region and keeps
    drag capture stable when the pointer leaves the original region.
    """

    def __init__(
        self,
        config: GestureConfig | None = None,
        *,
        region_map: RegionMap | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.config = config or GestureConfig()
        self.region_map = region_map
        self._clock = clock or time.monotonic
        self._pressed: _PressState | None = None
        self._last_click: tuple[MouseButton, int, int, float] | None = None
        self._pending_move: MouseEvent | None = None

    def reset(self) -> None:
        self._pressed = None
        self._last_click = None
        self._pending_move = None
        if self.region_map is not None:
            self.region_map.release_capture()

    # Region helpers -----------------------------------------------------
    def _annotate(self, event: MouseEvent, *, force_region: str | None = None) -> MouseEvent:
        if self.region_map is None:
            return event
        if force_region is not None:
            return event.with_region(force_region)
        return self.region_map.annotate(event)

    # Raw feed -----------------------------------------------------------
    def feed(self, event: MouseEvent, *, now: float | None = None) -> list[MouseEvent]:
        timestamp = self._clock() if now is None else float(now)
        action = event.action
        if action in (MouseAction.SCROLL_UP, MouseAction.SCROLL_DOWN):
            return [self._annotate(event)]
        if action is MouseAction.PRESS:
            return self._on_press(event, timestamp)
        if action is MouseAction.MOVE:
            return self._on_move(event, timestamp)
        if action is MouseAction.RELEASE:
            return self._on_release(event, timestamp)
        # Already-semantic events pass through annotated.
        return [self._annotate(event)]

    def _on_press(self, event: MouseEvent, now: float) -> list[MouseEvent]:
        region_id = event.region_id
        if region_id is None and self.region_map is not None:
            region = self.region_map.hit_test_event(event)
            region_id = region.id if region is not None else None
            if region is not None:
                # Capture drags against the pressed region.
                self.region_map.capture(region.id)
        self._pressed = _PressState(
            x=event.x,
            y=event.y,
            button=event.button,
            time=now,
            last_x=event.x,
            last_y=event.y,
            region_id=region_id,
        )
        self._pending_move = None
        return []

    def _on_move(self, event: MouseEvent, now: float) -> list[MouseEvent]:
        pressed = self._pressed
        if pressed is None:
            # Raw hover movement is not emitted to avoid noise; callers that
            # need hover can inspect the raw event directly.
            return []
        dx = event.x - pressed.x
        dy = event.y - pressed.y
        distance = max(abs(dx), abs(dy))
        if not pressed.dragging:
            if distance < self.config.drag_threshold:
                return []
            pressed.dragging = True
            delta_x = event.x - pressed.x
            delta_y = event.y - pressed.y
            pressed.last_x = event.x
            pressed.last_y = event.y
            drag_event = MouseEvent(
                action=MouseAction.DRAG,
                x=event.x,
                y=event.y,
                button=pressed.button,
                modifiers=event.modifiers,
                delta_x=delta_x,
                delta_y=delta_y,
                click_count=1,
                region_id=pressed.region_id,
            )
            return [self._annotate(drag_event, force_region=pressed.region_id if pressed.region_id else None)]
        delta_x = event.x - pressed.last_x
        delta_y = event.y - pressed.last_y
        pressed.last_x = event.x
        pressed.last_y = event.y
        drag_event = MouseEvent(
            action=MouseAction.DRAG,
            x=event.x,
            y=event.y,
            button=pressed.button,
            modifiers=event.modifiers,
            delta_x=delta_x,
            delta_y=delta_y,
            click_count=1,
            region_id=pressed.region_id,
        )
        return [self._annotate(drag_event, force_region=pressed.region_id if pressed.region_id else None)]

    def _on_release(self, event: MouseEvent, now: float) -> list[MouseEvent]:
        pressed = self._pressed
        if pressed is None:
            return []
        self._pressed = None
        if self.region_map is not None:
            self.region_map.release_capture()
        was_dragging = pressed.dragging
        button = pressed.button
        if was_dragging:
            # Drag ended at release; no click is synthesised.
            return []
        if button is MouseButton.RIGHT:
            click = MouseEvent(
                action=MouseAction.RIGHT_CLICK,
                x=event.x,
                y=event.y,
                button=button,
                modifiers=event.modifiers,
                click_count=1,
                region_id=pressed.region_id,
            )
            self._last_click = None
            return [self._annotate(click, force_region=pressed.region_id if pressed.region_id else None)]
        is_double = False
        if button is MouseButton.LEFT and self._last_click is not None:
            last_button, last_x, last_y, last_time = self._last_click
            if (
                last_button is button
                and (now - last_time) <= self.config.double_click_seconds
                and max(abs(event.x - last_x), abs(event.y - last_y)) <= self.config.click_distance
            ):
                is_double = True
        if is_double:
            self._last_click = None
            click = MouseEvent(
                action=MouseAction.DOUBLE_CLICK,
                x=event.x,
                y=event.y,
                button=button,
                modifiers=event.modifiers,
                click_count=2,
                region_id=pressed.region_id,
            )
        else:
            if button is MouseButton.LEFT:
                self._last_click = (button, event.x, event.y, now)
            else:
                self._last_click = None
            click = MouseEvent(
                action=MouseAction.CLICK,
                x=event.x,
                y=event.y,
                button=button,
                modifiers=event.modifiers,
                click_count=1,
                region_id=pressed.region_id,
            )
        return [self._annotate(click, force_region=pressed.region_id if pressed.region_id else None)]

    # Convenience raw-event helpers --------------------------------------
    def press(
        self,
        x: int,
        y: int,
        *,
        button: MouseButton | str = MouseButton.LEFT,
        modifiers: Modifiers = Modifiers.NONE,
        now: float | None = None,
        region_id: str | None = None,
    ) -> list[MouseEvent]:
        return self.feed(
            MouseEvent.press(x, y, button, modifiers, region_id=region_id),
            now=now,
        )

    def move(
        self,
        x: int,
        y: int,
        *,
        modifiers: Modifiers = Modifiers.NONE,
        now: float | None = None,
    ) -> list[MouseEvent]:
        return self.feed(MouseEvent.move(x, y, modifiers), now=now)

    def release(
        self,
        x: int,
        y: int,
        *,
        button: MouseButton | str = MouseButton.LEFT,
        modifiers: Modifiers = Modifiers.NONE,
        now: float | None = None,
    ) -> list[MouseEvent]:
        return self.feed(
            MouseEvent.release(x, y, button, modifiers),
            now=now,
        )

    def scroll(
        self,
        x: int,
        y: int,
        delta_y: int = 0,
        *,
        delta_x: int = 0,
        modifiers: Modifiers = Modifiers.NONE,
    ) -> list[MouseEvent]:
        return [self._annotate(MouseEvent.scroll(x, y, delta_y, delta_x=delta_x, modifiers=modifiers))]

    def click(
        self,
        x: int,
        y: int,
        *,
        button: MouseButton | str = MouseButton.LEFT,
        modifiers: Modifiers = Modifiers.NONE,
        now: float | None = None,
    ) -> list[MouseEvent]:
        """Convenience press+release pair at the same position."""

        timestamp = self._clock() if now is None else float(now)
        events = self.press(x, y, button=button, modifiers=modifiers, now=timestamp)
        events.extend(self.release(x, y, button=button, modifiers=modifiers, now=timestamp))
        return events
