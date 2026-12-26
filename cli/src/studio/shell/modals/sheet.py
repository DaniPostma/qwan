"""Sheet and drawer patterns with resize clamping and focus restore.

Sheets slide in from ``top``/``bottom`` (horizontal bands) and drawers from
``left``/``right`` (vertical side panels).  Both use the same
:class:`SheetSpec`/controller; the side determines sizing axis and semantics.
Overlay mode draws over the workspace with an optional backdrop and traps
input; docked mode shares the frame geometry without a scrim and leaves the
main surface visible.

The controller handles open/close/toggle, keyboard resize (when resizable),
scrolling, empty/loading/error states, backdrop clicks, Esc dismissal, and
deterministic focus capture/restore through :class:`~.focus.FocusRestore`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Optional

from .backdrop import BackdropSpec, BackdropTreatment, RenderTier, resolve_backdrop
from .escape import EscapeAction, EscapeContext, resolve_escape
from .focus import FocusRestore, FocusRestoreResult
from .input import (
    HitKind,
    KeyResult,
    MouseButton,
    MouseEvent,
    MouseResult,
    normalize_key,
    sheet_hit,
)
from .layout import OverlayRect, sheet_rect
from .models import (
    BackdropMode,
    DialogStatus,
    ModalButton,
    ModalSpec,
    OverlayLayer,
)


class SheetSide(str, Enum):
    LEFT = "left"
    RIGHT = "right"
    TOP = "top"
    BOTTOM = "bottom"


class DrawerSide(str, Enum):
    """Explicit drawer sides (left/right); normalized to :class:`SheetSide`."""

    LEFT = "left"
    RIGHT = "right"


class SheetMode(str, Enum):
    OVERLAY = "overlay"
    DOCKED = "docked"

    @property
    def is_overlay(self) -> bool:
        return self is SheetMode.OVERLAY


_SIDE_ALIASES = {
    "left": SheetSide.LEFT,
    "l": SheetSide.LEFT,
    "right": SheetSide.RIGHT,
    "r": SheetSide.RIGHT,
    "top": SheetSide.TOP,
    "t": SheetSide.TOP,
    "bottom": SheetSide.BOTTOM,
    "b": SheetSide.BOTTOM,
    "drawer": SheetSide.RIGHT,
    "sheet": SheetSide.BOTTOM,
}


def normalize_side(side: Any) -> SheetSide:
    if isinstance(side, SheetSide):
        return side
    if isinstance(side, DrawerSide):
        return SheetSide.LEFT if side is DrawerSide.LEFT else SheetSide.RIGHT
    text = str(getattr(side, "value", side) or "right").strip().lower()
    return _SIDE_ALIASES.get(text, SheetSide.RIGHT)


def normalize_mode(mode: Any) -> SheetMode:
    if isinstance(mode, SheetMode):
        return mode
    text = str(getattr(mode, "value", mode) or "overlay").strip().lower()
    return SheetMode.DOCKED if text in ("docked", "dock", "inline") else SheetMode.OVERLAY


@dataclass(frozen=True)
class SheetSpec:
    """Declarative description of a sheet or drawer panel."""

    id: str = "sheet"
    title: str = "Panel"
    side: SheetSide | str = SheetSide.RIGHT
    size: int = 36
    mode: SheetMode | str = SheetMode.OVERLAY
    body: str = ""
    eyebrow: str = ""
    buttons: tuple[ModalButton, ...] = ()
    footer_hints: tuple[tuple[str, str], ...] = ()
    backdrop: BackdropMode = BackdropMode.SCRIM
    dismissible: bool = True
    resizable: bool = True
    min_size: int = 20
    max_size: Optional[int] = None
    close_on_backdrop: bool = True
    help_text: str = ""
    empty_text: str = "Nothing to show yet"
    loading_text: str = "Loading…"
    error_text: str = ""
    busy: bool = False
    error: str = ""
    error_code: str = ""
    aria_label: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", str(self.id or "sheet"))
        object.__setattr__(self, "title", str(self.title or "Panel"))
        object.__setattr__(self, "side", normalize_side(self.side))
        object.__setattr__(self, "mode", normalize_mode(self.mode))
        object.__setattr__(self, "size", max(1, int(self.size)))
        object.__setattr__(self, "min_size", max(1, int(self.min_size)))
        if self.max_size is not None:
            object.__setattr__(self, "max_size", max(1, int(self.max_size)))
        object.__setattr__(self, "body", str(self.body or ""))
        object.__setattr__(self, "eyebrow", str(self.eyebrow or ""))
        normalized_buttons: list[ModalButton] = []
        for item in self.buttons or ():
            if isinstance(item, ModalButton):
                normalized_buttons.append(item)
            elif isinstance(item, Mapping):
                normalized_buttons.append(ModalButton(**dict(item)))
        object.__setattr__(self, "buttons", tuple(normalized_buttons))
        object.__setattr__(self, "footer_hints", tuple(tuple(hint) for hint in (self.footer_hints or ())))
        object.__setattr__(self, "backdrop", BackdropMode(self.backdrop))
        object.__setattr__(self, "dismissible", bool(self.dismissible))
        object.__setattr__(self, "resizable", bool(self.resizable))
        object.__setattr__(self, "close_on_backdrop", bool(self.close_on_backdrop))
        object.__setattr__(self, "help_text", str(self.help_text or ""))
        object.__setattr__(self, "empty_text", str(self.empty_text or "Nothing to show yet"))
        object.__setattr__(self, "loading_text", str(self.loading_text or "Loading…"))
        object.__setattr__(self, "error_text", str(self.error_text or ""))
        object.__setattr__(self, "busy", bool(self.busy))
        object.__setattr__(self, "error", str(self.error or ""))
        object.__setattr__(self, "error_code", str(self.error_code or ""))
        object.__setattr__(self, "aria_label", str(self.aria_label or self.title))
        object.__setattr__(self, "meta", dict(self.meta or {}))

    @property
    def is_drawer(self) -> bool:
        return self.side in (SheetSide.LEFT, SheetSide.RIGHT)

    @property
    def is_horizontal_band(self) -> bool:
        return self.side in (SheetSide.TOP, SheetSide.BOTTOM)

    @property
    def kind(self) -> str:
        return "drawer" if self.is_drawer else "sheet"

    @property
    def layer(self) -> OverlayLayer:
        return OverlayLayer.DRAWER if self.is_drawer else OverlayLayer.SHEET

    @property
    def accessible_name(self) -> str:
        return self.aria_label or self.title

    @property
    def traps_focus(self) -> bool:
        return bool(
            self.mode is SheetMode.OVERLAY
            and self.backdrop is not BackdropMode.NONE
        )

    @property
    def scrim_enabled(self) -> bool:
        return bool(
            self.mode is SheetMode.OVERLAY
            and self.backdrop in (BackdropMode.SCRIM, BackdropMode.DIM, BackdropMode.BLOCK)
        )

    def button(self, value: str) -> Optional[ModalButton]:
        for button in self.buttons:
            if button.value == value:
                return button
        return None

    def backdrop_spec(self) -> BackdropSpec:
        return BackdropSpec(
            mode=BackdropMode.NONE if self.mode is SheetMode.DOCKED else self.backdrop,
            label=self.accessible_name,
            block_input=self.traps_focus,
        )


@dataclass
class SheetState:
    """Live state of one sheet/drawer."""

    spec: SheetSpec
    open: bool = False
    size: int = 0
    scroll: int = 0
    status: DialogStatus = DialogStatus.IDLE
    busy: bool = False
    error: str = ""
    error_code: str = ""
    loading_text: str = ""
    hover: str = ""
    pressed: str = ""
    body_override: Optional[str] = None
    saved_focus: str = ""
    saved_fallbacks: tuple[str, ...] = ("main",)
    last_close_reason: str = ""

    def __post_init__(self) -> None:
        if self.size <= 0:
            self.size = self.spec.size
        if not self.loading_text:
            self.loading_text = self.spec.loading_text
        if self.busy is False and self.spec.busy:
            self.busy = True
            self.status = DialogStatus.BUSY
        if not self.error and self.spec.error:
            self.error = self.spec.error
            self.error_code = self.error_code or self.spec.error_code
            if self.status is DialogStatus.IDLE:
                self.status = DialogStatus.ERROR

    @property
    def closed(self) -> bool:
        return not self.open

    @property
    def is_busy(self) -> bool:
        return bool(self.busy or self.spec.busy)

    @property
    def has_error(self) -> bool:
        return bool(self.error or self.spec.error)

    @property
    def body(self) -> str:
        if self.body_override is not None:
            return self.body_override
        return self.spec.body

    @property
    def is_empty(self) -> bool:
        return not self.is_busy and not self.has_error and not self.body.strip()

    def rect(self, columns: int, rows: int) -> OverlayRect:
        return sheet_rect(
            columns,
            rows,
            self.spec.side.value,
            self.size,
            mode=self.spec.mode.value,
            min_size=self.spec.min_size,
            max_size=self.spec.max_size,
        )


def sheet_close_rect(rect: OverlayRect) -> Optional[OverlayRect]:
    """Hit region for the sheet header close affordance."""

    if rect.width < 5 or rect.height < 1:
        return None
    return OverlayRect(rect.right - 4, rect.y, 4, 1)


class SheetController:
    """State machine and input router for a sheet or drawer."""

    def __init__(self, spec: SheetSpec) -> None:
        self.spec = spec
        self.state = SheetState(spec=spec)
        self.focus_lookup: Optional[Callable[[str], bool]] = None
        self.background_focus: str = "main"
        self.background_fallbacks: tuple[str, ...] = ("main",)
        self.last_restore: Optional[FocusRestoreResult] = None
        self.announcement: str = ""

    # -- convenience properties -------------------------------------------

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def title(self) -> str:
        return self.spec.title

    @property
    def side(self) -> SheetSide:
        return self.spec.side

    @property
    def mode(self) -> SheetMode:
        return self.spec.mode

    @property
    def is_open(self) -> bool:
        return self.state.open

    @property
    def is_busy(self) -> bool:
        return self.state.is_busy

    @property
    def status(self) -> DialogStatus:
        return self.state.status

    @property
    def error(self) -> str:
        return self.state.error or self.spec.error

    @property
    def size(self) -> int:
        return self.state.size

    @property
    def body(self) -> str:
        return self.state.body

    @property
    def is_empty(self) -> bool:
        return self.state.is_empty

    @property
    def layer(self) -> OverlayLayer:
        return self.spec.layer

    @property
    def traps_focus(self) -> bool:
        return self.spec.traps_focus

    @property
    def blocks_background(self) -> bool:
        return bool(self.is_open and self.spec.mode is SheetMode.OVERLAY and self.spec.backdrop is not BackdropMode.NONE)

    def close_rect_for(self, columns: int, rows: int) -> Optional[OverlayRect]:
        return sheet_close_rect(self.rect(columns, rows))

    def rect(self, columns: int, rows: int) -> OverlayRect:
        return self.state.rect(columns, rows)

    def clamp_size(self, columns: int, rows: int) -> int:
        rect = self.state.rect(columns, rows)
        self.state.size = rect.width if self.spec.is_drawer else rect.height
        return self.state.size

    # -- lifecycle ---------------------------------------------------------

    def open(
        self,
        owner: str = "main",
        fallbacks: Iterable[str] = ("main",),
        *,
        existing: Optional[Callable[[str], bool]] = None,
    ) -> bool:
        if self.state.open:
            return False
        chain: list[str] = []
        for item in fallbacks or ("main",):
            text = str(item or "")
            if text and text not in chain:
                chain.append(text)
        if "main" not in chain:
            chain.append("main")
        self.state.open = True
        self.state.saved_focus = str(owner or "main")
        self.state.saved_fallbacks = tuple(chain)
        self.state.last_close_reason = ""
        self.state.status = DialogStatus.IDLE
        self.state.error = ""
        self.state.error_code = ""
        self.state.scroll = 0
        self.state.size = self.spec.size
        self.state.busy = bool(self.spec.busy)
        if self.state.busy:
            self.state.status = DialogStatus.BUSY
        self.background_focus = self.state.saved_focus
        self.background_fallbacks = self.state.saved_fallbacks
        if existing is not None:
            self.focus_lookup = existing
        self.announcement = f"{self.title} opened"
        return True

    def _saved_restore(self) -> FocusRestore:
        owner = self.state.saved_focus or self.background_focus or "main"
        fallbacks = self.state.saved_fallbacks or self.background_fallbacks or ("main",)
        return FocusRestore(owner, fallbacks)

    def _restore(self, existing: Optional[Any] = None) -> str:
        lookup = existing if existing is not None else self.focus_lookup
        saved = self._saved_restore()
        if callable(lookup):
            result = saved.resolve(lookup)
        elif lookup is not None:
            result = saved.resolve(lookup)
        else:
            candidates = {saved.original, "main"}
            candidates.update(saved.fallbacks)
            candidates.discard("")
            result = saved.resolve(candidates)
        self.last_restore = result
        self.background_focus = result.target
        self.announcement = result.announced or f"{self.title} closed"
        return result.target

    def close(
        self,
        reason: str = "close",
        *,
        existing: Optional[Any] = None,
        force: bool = False,
    ) -> Optional[str]:
        if not self.state.open:
            return None
        dismiss = reason in ("cancel", "dismiss", "esc", "backdrop", "click_outside", "close_button")
        if not force:
            if dismiss and not self.spec.dismissible:
                self.announcement = "This panel cannot be dismissed"
                return None
            if self.state.is_busy and not bool(self.spec.meta.get("allow_busy_cancel", False)):
                self.announcement = self.state.loading_text or self.spec.loading_text
                return None
        self.state.open = False
        self.state.last_close_reason = str(reason)
        self.state.busy = False
        self.state.loading_text = ""
        self.state.hover = ""
        self.state.pressed = ""
        self.state.status = DialogStatus.CANCELLED if dismiss else DialogStatus.IDLE
        target = self._restore(existing)
        return target

    def dismiss(self, *, existing: Optional[Any] = None) -> Optional[str]:
        return self.close("cancel", existing=existing)

    def toggle(
        self,
        owner: str = "main",
        fallbacks: Iterable[str] = ("main",),
        *,
        existing: Optional[Any] = None,
    ) -> bool:
        if self.state.open:
            self.close("toggle", existing=existing)
            return False
        return self.open(owner, fallbacks, existing=existing if callable(existing) else None)

    def show(self) -> None:
        self.state.open = True
        self.state.status = DialogStatus.IDLE

    def hide(self) -> None:
        self.state.open = False

    # -- sizing / scrolling -----------------------------------------------

    def set_size(self, size: int, *, columns: int = 120, rows: int = 40) -> int:
        if not self.spec.resizable:
            return self.state.size
        rect = sheet_rect(
            columns,
            rows,
            self.spec.side.value,
            max(1, int(size)),
            mode=self.spec.mode.value,
            min_size=self.spec.min_size,
            max_size=self.spec.max_size,
        )
        new_size = rect.width if self.spec.is_drawer else rect.height
        self.state.size = new_size
        self.announcement = f"{self.title} size {new_size}"
        return new_size

    def resize(self, delta: int, *, columns: int = 120, rows: int = 40) -> int:
        if not self.spec.resizable:
            return self.state.size
        return self.set_size(self.state.size + int(delta), columns=columns, rows=rows)

    def scroll(self, delta: int, *, maximum: int = 1000) -> int:
        self.state.scroll = max(0, min(int(maximum), self.state.scroll + int(delta)))
        return self.state.scroll

    # -- content states ----------------------------------------------------

    def set_busy(self, busy: bool = True, text: str = "") -> None:
        self.state.busy = bool(busy)
        if busy:
            self.state.status = DialogStatus.BUSY
            self.state.loading_text = str(text or self.spec.loading_text)
            self.state.error = ""
            self.state.error_code = ""
        else:
            self.state.status = DialogStatus.IDLE
            self.state.loading_text = self.spec.loading_text
        self.announcement = self.state.loading_text if busy else self.title

    def set_error(self, message: str, code: str = "") -> None:
        self.state.busy = False
        self.state.status = DialogStatus.ERROR
        self.state.error = str(message or "Something went wrong")
        if code:
            self.state.error_code = str(code)
        self.state.loading_text = ""
        self.announcement = self.state.error or self.spec.error_text

    def clear_error(self) -> None:
        self.state.error = ""
        self.state.error_code = ""
        if self.state.status is DialogStatus.ERROR:
            self.state.status = DialogStatus.IDLE

    def set_body(self, body: Optional[str]) -> None:
        self.state.body_override = None if body is None else str(body)

    def reset_body(self) -> None:
        self.state.body_override = None

    def accessible_summary(self) -> dict[str, Any]:
        return {
            "name": self.spec.accessible_name,
            "kind": self.spec.kind,
            "side": self.spec.side.value,
            "mode": self.spec.mode.value,
            "open": self.state.open,
            "size": self.state.size,
            "busy": self.is_busy,
            "status": self.state.status.value,
            "error": self.error,
            "empty": self.is_empty,
            "close_on_backdrop": self.spec.close_on_backdrop,
            "help": self.spec.help_text,
            "focus_restore": self.background_focus,
        }

    def backdrop_request(self) -> BackdropSpec:
        return self.spec.backdrop_spec()

    def backdrop_treatment(
        self,
        *,
        tier: Any = RenderTier.ANSI16,
        ascii_mode: bool = False,
        reduced_motion: bool = False,
    ) -> BackdropTreatment:
        return resolve_backdrop(
            self.spec.backdrop_spec(),
            tier=tier,
            ascii_mode=ascii_mode,
            reduced_motion=reduced_motion,
            focus_trapped=self.traps_focus,
        )

    def to_modal_spec(self) -> ModalSpec:
        """Renderable snapshot of the sheet content and state."""

        return self._build_modal_spec(self.state.body, self.state)

    def _build_modal_spec(self, body: str, state: SheetState) -> ModalSpec:
        spec = ModalSpec(
            kind=self.spec.kind,
            title=self.spec.title,
            body=body,
            eyebrow=self.spec.eyebrow,
            buttons=tuple(self.spec.buttons),
            footer_hints=tuple(self.spec.footer_hints),
            meta=dict(self.spec.meta),
            dismissible=self.spec.dismissible,
            layer=self.spec.layer,
            backdrop=BackdropMode.NONE if self.spec.mode is SheetMode.DOCKED else self.spec.backdrop,
            help_text=self.spec.help_text,
            busy=state.is_busy,
            busy_label=self.spec.loading_text,
            loading_text=state.loading_text or self.spec.loading_text,
            error=state.error,
            error_code=state.error_code,
            close_on_backdrop=self.spec.close_on_backdrop,
            empty_text=self.spec.empty_text,
            aria_label=self.spec.accessible_name,
        )
        # Sheet-specific empty/error copy lives in metadata for renderers.
        spec.meta.setdefault("sheet_empty_text", self.spec.empty_text)
        spec.meta.setdefault("sheet_loading_text", self.spec.loading_text)
        spec.meta.setdefault("sheet_error_text", self.spec.error_text)
        spec.meta.setdefault("sheet_mode", self.spec.mode.value)
        spec.meta.setdefault("sheet_side", self.spec.side.value)
        spec.meta.setdefault("sheet_scroll", state.scroll)
        return spec

    # -- keyboard ----------------------------------------------------------

    def _escape_context(self) -> EscapeContext:
        allow = bool(self.spec.meta.get("allow_busy_cancel", False))
        return EscapeContext(
            kind="sheet",
            dismissible=self.spec.dismissible,
            busy=self.state.is_busy,
            allow_busy_cancel=allow,
            busy_label=self.spec.loading_text,
            close_on_backdrop=self.spec.close_on_backdrop,
            layer=self.spec.layer.value,
        )

    def handle_key(self, key: Any) -> KeyResult:
        normalized = normalize_key(key)
        result = KeyResult(key=normalized)
        if not self.state.open and normalized not in ("Esc", "Escape"):
            return result
        if normalized in ("Esc", "Escape", "Ctrl-C") or normalized.startswith("Ctrl-C"):
            context = self._escape_context()
            decision = resolve_escape(context, key="Ctrl-C" if normalized.startswith("Ctrl-C") else "Esc")
            if decision.action is EscapeAction.BLOCK:
                result.handled = True
                result.blocked = True
                result.action = "block"
                result.announcement = decision.announce or decision.hint
                self.announcement = result.announcement
                return result
            target = self.close("cancel" if decision.action is EscapeAction.CANCEL else "close")
            result.handled = True
            result.action = "close"
            result.close = target is not None
            result.blocked = target is None
            result.outcome = target
            result.announcement = decision.announce or self.announcement
            return result
        if normalized in ("Up", "Down", "PageUp", "PageDown", "Home", "End"):
            delta = {
                "Up": -1,
                "Down": 1,
                "PageUp": -10,
                "PageDown": 10,
            }.get(normalized, 0)
            if normalized == "Home":
                self.state.scroll = 0
            elif normalized == "End":
                self.state.scroll = 1000
            else:
                self.scroll(delta)
            result.handled = True
            result.action = "scroll"
            result.value = str(self.state.scroll)
            result.announcement = f"Scroll {self.state.scroll}"
            return result
        if normalized in ("Left", "Right") and self.spec.resizable and not self.state.is_busy:
            delta = -2 if normalized == "Left" else 2
            size = self.resize(delta)
            result.handled = True
            result.action = "resize"
            result.value = str(size)
            result.announcement = self.announcement
            return result
        return result

    # -- mouse -------------------------------------------------------------

    def handle_mouse(self, event: MouseEvent, columns: int, rows: int) -> MouseResult:
        result = MouseResult()
        if not self.state.open:
            return result
        rect = self.rect(columns, rows)
        hit = sheet_hit(rect, event.x, event.y, header_rows=1)
        if event.is_wheel:
            if hit.kind is HitKind.OUTSIDE:
                result.handled = False
                result.hit = HitKind.OUTSIDE
                return result
            new_scroll = self.scroll(event.wheel_delta)
            result.handled = True
            result.hit = hit.kind
            result.action = "scroll"
            result.scroll = new_scroll
            result.value = str(new_scroll)
            return result
        if event.button is MouseButton.MOVE or event.action in ("hover", "move"):
            close_rect = sheet_close_rect(rect)
            if close_rect is not None and close_rect.contains(event.x, event.y):
                self.state.hover = "close"
            elif hit.kind is HitKind.BODY:
                self.state.hover = "body"
            else:
                self.state.hover = ""
            result.handled = hit.is_inside
            result.hit = hit.kind
            result.action = "hover"
            result.value = self.state.hover
            return result
        if event.button is not MouseButton.LEFT:
            result.handled = hit.is_inside
            result.hit = hit.kind
            result.action = "ignored"
            result.blocked = not hit.is_inside
            return result
        if hit.kind is HitKind.OUTSIDE:
            if not self.spec.scrim_enabled:
                # Docked panels and backdrop-less overlays leave the
                # surrounding shell interactive.
                result.handled = False
                result.hit = HitKind.OUTSIDE
                return result
            if self.state.is_busy and not bool(self.spec.meta.get("allow_busy_cancel", False)):
                result.handled = True
                result.hit = HitKind.OUTSIDE
                result.action = "block"
                result.blocked = True
                result.announcement = self.state.loading_text or self.spec.loading_text
                self.announcement = result.announcement
                return result
            if not self.spec.close_on_backdrop or not self.spec.dismissible:
                result.handled = True
                result.hit = HitKind.OUTSIDE
                result.action = "block"
                result.blocked = True
                result.announcement = "This panel stays open"
                self.announcement = result.announcement
                return result
            target = self.close("backdrop")
            result.handled = True
            result.hit = HitKind.OUTSIDE
            result.action = "close"
            result.outcome = target
            result.close = target is not None
            result.blocked = target is None
            result.announcement = self.announcement if target is None else "Closed"
            return result
        close_rect = sheet_close_rect(rect)
        if close_rect is not None and close_rect.contains(event.x, event.y):
            target = self.close("close_button")
            result.handled = True
            result.hit = HitKind.HEADER
            result.value = "close"
            result.action = "close"
            result.outcome = target
            result.close = target is not None
            result.blocked = target is None
            result.announcement = self.announcement if target is None else "Closed"
            return result
        if hit.kind is HitKind.BODY:
            result.handled = True
            result.hit = hit.kind
            result.action = "click"
            return result
        result.handled = True
        result.hit = hit.kind
        result.action = "click"
        return result


# SheetCloseRect is the helper used by renderers; exposed as ``close_rect`` too.
close_rect = sheet_close_rect

__all__ = [
    "DrawerSide",
    "SheetController",
    "SheetMode",
    "SheetSide",
    "SheetSpec",
    "SheetState",
    "close_rect",
    "normalize_mode",
    "normalize_side",
    "sheet_close_rect",
]
