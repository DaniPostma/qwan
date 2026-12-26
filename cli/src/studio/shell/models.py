"""Data models for the QWAN Studio shell redesign.

All objects in this module are pure Python value types (standard library only)
so they can be imported without Rich or Textual installed.  Rendering modules
consume these models to produce Rich, Textual, or plain-text output.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Mapping, Optional, Sequence


class Breakpoint(str, Enum):
    """Responsive terminal size class from ``docs/spec/cli-theme.md``."""

    WIDE = "wide"                  # >= 140 cols
    COMFORTABLE = "comfortable"    # 100..139
    STANDARD = "standard"          # 80..99
    COMPACT = "compact"            # 60..79
    NARROW = "narrow"              # 48..59
    TOO_SMALL = "too-small"        # < 48 cols or < 16 rows

    @classmethod
    def for_size(cls, columns: int, rows: int = 24) -> "Breakpoint":
        cols = int(columns)
        height = int(rows)
        if cols < 48 or height < 16:
            return cls.TOO_SMALL
        if cols < 60:
            return cls.NARROW
        if cols < 80:
            return cls.COMPACT
        if cols < 100:
            return cls.STANDARD
        if cols < 140:
            return cls.COMFORTABLE
        return cls.WIDE

    @property
    def order(self) -> int:
        return _BREAKPOINT_ORDER[self]

    @property
    def label(self) -> str:
        return self.value.replace("-", " ")


_BREAKPOINT_ORDER = {
    Breakpoint.TOO_SMALL: 0,
    Breakpoint.NARROW: 1,
    Breakpoint.COMPACT: 2,
    Breakpoint.STANDARD: 3,
    Breakpoint.COMFORTABLE: 4,
    Breakpoint.WIDE: 5,
}


class Tone(str, Enum):
    """Semantic signal carried by components, toasts, and status words."""

    NEUTRAL = "neutral"
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"
    ACCENT = "accent"


class StatusState(str, Enum):
    """Shell status-bar state vocabulary."""

    READY = "ready"
    RUNNING = "running"
    WARNING = "warning"
    ERROR = "error"
    IDLE = "idle"
    LOADING = "loading"
    CANCELLED = "cancelled"


class Region(str, Enum):
    """Focus regions in the tab order from ``cli-keybinds.md``."""

    TOPBAR = "topbar"
    SIDEBAR = "sidebar"
    MAIN = "main"
    CONTEXT = "context"
    MODAL = "modal"
    STATUS = "status"


class ScreenKind(str, Enum):
    """Top-level shell surface variants."""

    WORKSPACE = "workspace"
    ONBOARDING = "onboarding"
    RECENT = "recent"
    HELP = "help"
    PALETTE = "palette"
    NOTIFICATIONS = "notifications"


@dataclass(frozen=True)
class Rect:
    """Integer cell rectangle using top-left origin."""

    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "x", int(self.x))
        object.__setattr__(self, "y", int(self.y))
        object.__setattr__(self, "width", max(0, int(self.width)))
        object.__setattr__(self, "height", max(0, int(self.height)))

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
    def is_empty(self) -> bool:
        return self.width <= 0 or self.height <= 0

    def contains(self, x: int, y: int) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    def inset(self, dx: int, dy: Optional[int] = None) -> "Rect":
        vertical = dx if dy is None else dy
        width = max(0, self.width - 2 * dx)
        height = max(0, self.height - 2 * vertical)
        return Rect(self.x + dx, self.y + vertical, width, height)

    def inset_left(self, amount: int) -> "Rect":
        amount = max(0, min(amount, self.width))
        return Rect(self.x + amount, self.y, self.width - amount, self.height)

    def inset_right(self, amount: int) -> "Rect":
        amount = max(0, min(amount, self.width))
        return Rect(self.x, self.y, self.width - amount, self.height)

    def intersect(self, other: "Rect") -> "Rect":
        x = max(self.x, other.x)
        y = max(self.y, other.y)
        right = min(self.right, other.right)
        bottom = min(self.bottom, other.bottom)
        return Rect(x, y, max(0, right - x), max(0, bottom - y))

    def clip(self, bounds: "Rect") -> "Rect":
        return self.intersect(bounds)

    def translate(self, dx: int, dy: int) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.width, self.height)

    def split_vertical(self, left_width: int, gap: int = 0) -> tuple["Rect", "Rect"]:
        left = Rect(self.x, self.y, min(max(0, left_width), self.width), self.height)
        used = left.width + gap
        right = Rect(self.x + used, self.y, max(0, self.width - used), self.height)
        return left, right

    def split_horizontal(self, top_height: int, gap: int = 0) -> tuple["Rect", "Rect"]:
        top = Rect(self.x, self.y, self.width, min(max(0, top_height), self.height))
        used = top.height + gap
        bottom = Rect(self.x, self.y + used, self.width, max(0, self.height - used))
        return top, bottom

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.width, self.height)


@dataclass(frozen=True)
class BreadcrumbSegment:
    """One navigation crumb; ``view_id`` makes the crumb clickable."""

    label: str
    view_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {"label": self.label, "view_id": self.view_id}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BreadcrumbSegment":
        return cls(str(data.get("label", "")), data.get("view_id"))


@dataclass(frozen=True)
class TabSpec:
    """A pane tab descriptor."""

    id: str
    label: str
    icon: str = ""
    badge: str = ""
    tone: Tone = Tone.NEUTRAL
    disabled: bool = False
    closable: bool = False
    attention: bool = False
    tooltip: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "icon": self.icon,
            "badge": self.badge,
            "tone": self.tone.value,
            "disabled": self.disabled,
            "closable": self.closable,
            "attention": self.attention,
            "tooltip": self.tooltip,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TabSpec":
        try:
            tone = Tone(str(data.get("tone", "neutral")))
        except ValueError:
            tone = Tone.NEUTRAL
        return cls(
            id=str(data.get("id", "tab")),
            label=str(data.get("label", "")),
            icon=str(data.get("icon", "")),
            badge=str(data.get("badge", "")),
            tone=tone,
            disabled=bool(data.get("disabled", False)),
            closable=bool(data.get("closable", False)),
            attention=bool(data.get("attention", False)),
            tooltip=str(data.get("tooltip", "")),
        )


@dataclass(frozen=True)
class ViewSpec:
    """A screen/view registered with the shell.

    ``factory`` is an optional callable returning arbitrary content for the
    view; integration layers (A38/A39/A40) may supply their own renderers
    instead by keying off ``id``.
    """

    id: str
    title: str
    icon: str = ""
    group: str = "Screen"
    description: str = ""
    order: int = 100
    shortcut: str = ""
    keywords: tuple[str, ...] = ()
    plugin: str = ""
    enabled: bool = True
    factory: Optional[Any] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "keywords", tuple(self.keywords))

    @property
    def qualified_id(self) -> str:
        return f"{self.plugin}.{self.id}" if self.plugin else self.id

    @property
    def navigation_label(self) -> str:
        return f"Go: {self.title}"


@dataclass(frozen=True)
class ActionSpec:
    """A palette-reachable shell action."""

    id: str
    title: str
    group: str = "Action"
    description: str = ""
    keys: tuple[str, ...] = ()
    subtitle: str = ""
    keywords: tuple[str, ...] = ()
    enabled: bool = True
    dangerous: bool = False
    callback: Optional[Any] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "keys", tuple(self.keys))
        object.__setattr__(self, "keywords", tuple(self.keywords))


@dataclass(frozen=True)
class RecentProject:
    """Entry in the recent-projects launcher / sidebar recent group."""

    name: str
    path: str
    model_target: str = ""
    kind: str = "project"
    last_opened: str = ""
    pinned: bool = False
    exists: Optional[bool] = None
    meta: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "meta", dict(self.meta))

    @property
    def display_label(self) -> str:
        return self.model_target or self.name

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "model_target": self.model_target,
            "kind": self.kind,
            "last_opened": self.last_opened,
            "pinned": self.pinned,
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RecentProject":
        return cls(
            name=str(data.get("name", "untitled")),
            path=str(data.get("path", "")),
            model_target=str(data.get("model_target", "")),
            kind=str(data.get("kind", "project")),
            last_opened=str(data.get("last_opened", "")),
            pinned=bool(data.get("pinned", False)),
            meta=dict(data.get("meta") or {}),
        )


@dataclass(frozen=True)
class OnboardingStep:
    """One step of first-run onboarding."""

    id: str
    title: str
    body: str
    hint: str = ""
    action_label: str = ""
    optional: bool = False


DEFAULT_ONBOARDING_STEPS: tuple[OnboardingStep, ...] = (
    OnboardingStep(
        id="welcome",
        title="Welcome to QWAN Studio",
        body=(
            "A calm terminal workspace for compiling, training, and inspecting "
            "QWAN models. Everything is keyboard-first and reachable from the "
            "command palette."
        ),
        hint="Press Enter to continue · Esc to skip onboarding",
        action_label="Get started",
    ),
    OnboardingStep(
        id="project",
        title="Choose a workspace",
        body=(
            "Studio works against a QWAN project folder. Pick a recent project "
            "or run `qwan init` in a terminal to create one."
        ),
        hint="Recent projects are always available from Home",
        action_label="Open workspace",
    ),
    OnboardingStep(
        id="navigate",
        title="Move without leaving the keyboard",
        body=(
            "Tab moves focus between regions, F6 jumps Sidebar → Main → Context. "
            "Ctrl-K opens the command palette and ? shows every binding."
        ),
        hint="Sidebar: Ctrl-B · Context: Ctrl-\\ · Help: ? or F1",
        action_label="Continue",
    ),
    OnboardingStep(
        id="ready",
        title="You're ready",
        body=(
            "Themes follow the terminal automatically. Cycle them with F2, "
            "reduced motion is honoured from QWAN_REDUCED_MOTION, and your "
            "layout is restored next time."
        ),
        hint="Press Enter to enter the workspace",
        action_label="Enter Studio",
    ),
)


@dataclass
class LayoutState:
    """Persisted workspace layout preferences."""

    sidebar_collapsed: bool = False
    sidebar_width: int = 26
    context_visible: bool = True
    context_width: int = 34
    active_view: str = "home"
    active_tab: str = "home"
    split_ratio: float = 0.5
    screen: str = ScreenKind.WORKSPACE.value

    def __post_init__(self) -> None:
        self.sidebar_width = max(20, min(40, int(self.sidebar_width)))
        self.context_width = max(28, min(48, int(self.context_width)))
        self.split_ratio = max(0.2, min(0.8, float(self.split_ratio)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "sidebar_collapsed": self.sidebar_collapsed,
            "sidebar_width": self.sidebar_width,
            "context_visible": self.context_visible,
            "context_width": self.context_width,
            "active_view": self.active_view,
            "active_tab": self.active_tab,
            "split_ratio": self.split_ratio,
            "screen": self.screen,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "LayoutState":
        return cls(
            sidebar_collapsed=bool(data.get("sidebar_collapsed", False)),
            sidebar_width=int(data.get("sidebar_width", 26)),
            context_visible=bool(data.get("context_visible", True)),
            context_width=int(data.get("context_width", 34)),
            active_view=str(data.get("active_view", "home")),
            active_tab=str(data.get("active_tab", "home")),
            split_ratio=float(data.get("split_ratio", 0.5)),
            screen=str(data.get("screen", ScreenKind.WORKSPACE.value)),
        )


@dataclass
class SessionState:
    """Complete persisted shell session (layout, recents, onboarding)."""

    version: int = 1
    theme: str = "qwan-dark"
    keymap: str = "default"
    motion: str = "auto"
    last_project: str = ""
    recents: list[RecentProject] = field(default_factory=list)
    onboarding_complete: bool = False
    onboarding_step: int = 0
    layout: LayoutState = field(default_factory=LayoutState)
    tabs: list[TabSpec] = field(default_factory=list)
    active_tab: str = "home"
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "theme": self.theme,
            "keymap": self.keymap,
            "motion": self.motion,
            "last_project": self.last_project,
            "recents": [item.to_dict() for item in self.recents],
            "onboarding_complete": self.onboarding_complete,
            "onboarding_step": self.onboarding_step,
            "layout": self.layout.to_dict(),
            "tabs": [tab.to_dict() for tab in self.tabs],
            "active_tab": self.active_tab,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SessionState":
        recents = []
        for raw in data.get("recents") or ():
            if isinstance(raw, Mapping):
                recents.append(RecentProject.from_dict(raw))
        tabs = []
        for raw in data.get("tabs") or ():
            if isinstance(raw, Mapping):
                tabs.append(TabSpec.from_dict(raw))
        layout_raw = data.get("layout")
        layout = (
            LayoutState.from_dict(layout_raw)
            if isinstance(layout_raw, Mapping)
            else LayoutState()
        )
        return cls(
            version=int(data.get("version", 1)),
            theme=str(data.get("theme", "qwan-dark")),
            keymap=str(data.get("keymap", "default")),
            motion=str(data.get("motion", "auto")),
            last_project=str(data.get("last_project", "")),
            recents=recents,
            onboarding_complete=bool(data.get("onboarding_complete", False)),
            onboarding_step=max(0, int(data.get("onboarding_step", 0))),
            layout=layout,
            tabs=tabs,
            active_tab=str(data.get("active_tab", "home")),
            updated_at=str(data.get("updated_at", "")),
        )


@dataclass(frozen=True)
class ShellStatus:
    """Status-bar snapshot (left state cluster + right context cluster)."""

    state: StatusState = StatusState.READY
    context: str = ""
    project: str = ""
    profile: str = ""
    theme: str = ""
    keymap_mode: str = ""
    transient: str = ""
    transient_until: float = 0.0
    progress: Optional[float] = None
    elapsed_seconds: Optional[int] = None
    health_warning: str = ""

    @property
    def word(self) -> str:
        return self.state.value

    @property
    def tone(self) -> Tone:
        return _STATUS_TONES.get(self.state, Tone.NEUTRAL)

    @property
    def glyph_key(self) -> str:
        return _STATUS_GLYPHS.get(self.state, "status_idle")


_STATUS_TONES = {
    StatusState.READY: Tone.SUCCESS,
    StatusState.RUNNING: Tone.INFO,
    StatusState.WARNING: Tone.WARNING,
    StatusState.ERROR: Tone.ERROR,
    StatusState.IDLE: Tone.NEUTRAL,
    StatusState.LOADING: Tone.ACCENT,
    StatusState.CANCELLED: Tone.WARNING,
}

_STATUS_GLYPHS = {
    StatusState.READY: "status_ready",
    StatusState.RUNNING: "status_running",
    StatusState.WARNING: "status_warning",
    StatusState.ERROR: "status_error",
    StatusState.IDLE: "status_idle",
    StatusState.LOADING: "status_running",
    StatusState.CANCELLED: "status_cancelled",
}


@dataclass(frozen=True)
class TopBarState:
    """Top bar content."""

    brand: str = "QWAN"
    project: str = ""
    profile: str = ""
    screen_title: str = ""
    theme_chip: str = ""
    palette_hint: str = "Commands"
    palette_key: str = "Ctrl-K"
    running: bool = False
    no_project: bool = False


@dataclass(frozen=True)
class SidebarItem:
    """One navigation row in the sidebar."""

    id: str
    label: str
    icon: str = ""
    badge: str = ""
    tone: Tone = Tone.NEUTRAL
    active: bool = False
    disabled: bool = False
    section: str = "nav"


@dataclass(frozen=True)
class SidebarState:
    """Sidebar content model."""

    workspace_label: str = "WORKSPACE"
    project_name: str = ""
    model_target: str = ""
    items: tuple[SidebarItem, ...] = ()
    recents: tuple[RecentProject, ...] = ()
    version: str = ""
    health_warning: str = ""
    no_project: bool = False
    collapsed: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))
        object.__setattr__(self, "recents", tuple(self.recents))


@dataclass(frozen=True)
class KeyHint:
    """A single key + label pair shown in a hint row or modal footer."""

    key: str
    label: str


@dataclass(frozen=True)
class ShellSnapshot:
    """Complete data model for one shell frame.

    Components render this snapshot into a :class:`canvas.Canvas` (plain or
    Rich).  Textual widgets derive their live state from the same structures.
    """

    width: int = 100
    height: int = 30
    breakpoint: Breakpoint = Breakpoint.COMFORTABLE
    theme_name: str = "qwan-dark"
    topbar: TopBarState = field(default_factory=TopBarState)
    breadcrumbs: tuple[BreadcrumbSegment, ...] = ()
    sidebar: SidebarState = field(default_factory=SidebarState)
    tabs: tuple[TabSpec, ...] = ()
    active_tab: str = ""
    main_lines: tuple[str, ...] = ()
    context_lines: tuple[str, ...] = ()
    key_hints: tuple[KeyHint, ...] = ()
    status: ShellStatus = field(default_factory=ShellStatus)
    toasts: tuple[Any, ...] = ()
    modal: Optional[Any] = None
    overlay: Optional[Any] = None
    active_region: Region = Region.MAIN
    show_context: bool = True
    screen: ScreenKind = ScreenKind.WORKSPACE
    message: str = ""

    def with_size(self, width: int, height: int) -> "ShellSnapshot":
        return replace(
            self,
            width=max(1, int(width)),
            height=max(1, int(height)),
            breakpoint=Breakpoint.for_size(width, height),
        )


__all__ = [
    "ActionSpec",
    "Breakpoint",
    "BreadcrumbSegment",
    "DEFAULT_ONBOARDING_STEPS",
    "LayoutState",
    "OnboardingStep",
    "RecentProject",
    "Rect",
    "Region",
    "ScreenKind",
    "SessionState",
    "ShellSnapshot",
    "ShellStatus",
    "SidebarItem",
    "SidebarState",
    "StatusState",
    "TabSpec",
    "Tone",
    "TopBarState",
    "ViewSpec",
    "KeyHint",
]
