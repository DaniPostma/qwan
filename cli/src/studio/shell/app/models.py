"""Core value objects for the Run 4 Studio app shell.

Everything in this module is standard-library only and importable without
Rich or Textual.  Geometry rectangles use the Run 4 design layout
:class:`studio.design.layout.geometry.Rect` so the shell shares one cell
model with the design system.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Mapping, Optional, Sequence, Tuple

from studio.design.layout.geometry import Rect

MIN_WIDTH = 48
MIN_HEIGHT = 16
SIDEBAR_MIN = 20
SIDEBAR_MAX = 32
SIDEBAR_DEFAULT = 26
SIDEBAR_RAIL = 4
CONTEXT_MIN = 28
CONTEXT_DEFAULT = 34
CONTEXT_MAX = 40
MAIN_MIN = 40
STACK_MIN_ROWS = 8
GUTTER_WIDE = 2
GUTTER_MID = 1
GUTTER_NARROW = 0


class Breakpoint(str, Enum):
    """Responsive width class from docs/spec/studio-design.md section 4.2."""

    WIDE = "wide"
    COMFORTABLE = "comfortable"
    STANDARD = "standard"
    COMPACT = "compact"
    NARROW = "narrow"
    TOO_SMALL = "too-small"

    @classmethod
    def for_size(cls, cols: int, rows: int) -> "Breakpoint":
        cols = int(cols)
        rows = int(rows)
        if cols < MIN_WIDTH or rows < MIN_HEIGHT:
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
    def label(self) -> str:
        return self.value


class DensityMode(str, Enum):
    """User-facing density cycle (comfortable / compact / dense)."""

    COMFORTABLE = "comfortable"
    COMPACT = "compact"
    DENSE = "dense"

    @classmethod
    def parse(cls, value: Any) -> "DensityMode":
        if isinstance(value, cls):
            return value
        text = str(value or "comfortable").strip().lower()
        aliases = {
            "comfortable": cls.COMFORTABLE,
            "default": cls.COMFORTABLE,
            "cozy": cls.COMFORTABLE,
            "compact": cls.COMPACT,
            "dense": cls.DENSE,
            "tight": cls.DENSE,
        }
        return aliases.get(text, cls.COMFORTABLE)

    def next(self) -> "DensityMode":
        order = (DensityMode.COMFORTABLE, DensityMode.COMPACT, DensityMode.DENSE)
        return order[(order.index(self) + 1) % len(order)]

    @property
    def label(self) -> str:
        return self.value.capitalize()

    @property
    def token_density(self) -> str:
        # The Run 4 token package exposes comfortable and compact; dense maps
        # to its compact spacing tier while retaining its distinct label.
        return "compact" if self is not DensityMode.COMFORTABLE else "comfortable"


class FocusRegion(str, Enum):
    TOPBAR = "topbar"
    SPINE = "spine"
    SIDEBAR = "sidebar"
    MAIN = "main"
    SECONDARY = "secondary"
    CONTEXT = "context"
    OVERLAY = "overlay"
    STATUS = "status"


class OverlayKind(str, Enum):
    NONE = "none"
    PALETTE = "palette"
    HELP = "help"
    NOTIFICATIONS = "notifications"
    CONFIRM = "confirm"
    INPUT = "input"


class StatusState(str, Enum):
    READY = "ready"
    RUNNING = "running"
    WARNING = "warning"
    ERROR = "error"
    IDLE = "idle"
    LOADING = "loading"
    CANCELLED = "cancelled"

    @property
    def glyph_name(self) -> str:
        return {
            StatusState.READY: "success",
            StatusState.RUNNING: "running",
            StatusState.WARNING: "warning",
            StatusState.ERROR: "error",
            StatusState.IDLE: "queued",
            StatusState.LOADING: "spinner_static",
            StatusState.CANCELLED: "skipped",
        }[self]

    @property
    def token(self) -> str:
        return {
            StatusState.READY: "success",
            StatusState.RUNNING: "accent",
            StatusState.WARNING: "warning",
            StatusState.ERROR: "error",
            StatusState.IDLE: "text_muted",
            StatusState.LOADING: "info",
            StatusState.CANCELLED: "text_muted",
        }[self]

    @property
    def label(self) -> str:
        return {
            StatusState.READY: "ready",
            StatusState.RUNNING: "running",
            StatusState.WARNING: "warning",
            StatusState.ERROR: "error",
            StatusState.IDLE: "idle",
            StatusState.LOADING: "loading",
            StatusState.CANCELLED: "cancelled",
        }[self]


class Severity(str, Enum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"

    @property
    def glyph_name(self) -> str:
        return {
            Severity.INFO: "info",
            Severity.SUCCESS: "success",
            Severity.WARNING: "warning",
            Severity.ERROR: "error",
        }[self]

    @property
    def token(self) -> str:
        return {
            Severity.INFO: "info",
            Severity.SUCCESS: "success",
            Severity.WARNING: "warning",
            Severity.ERROR: "error",
        }[self]


@dataclass(frozen=True)
class KeyHint:
    key: str
    label: str

    def text(self) -> str:
        return f"{self.key} {self.label}"


@dataclass(frozen=True)
class TabSpec:
    id: str
    label: str
    glyph_name: str = "ui_file"


@dataclass(frozen=True)
class ActionSpec:
    id: str
    label: str
    description: str
    group: str = "General"
    key: str = ""
    enabled: bool = True
    disabled_reason: str = ""
    destructive: bool = False
    confirm_title: str = ""
    confirm_message: str = ""
    confirm_label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "group": self.group,
            "key": self.key,
            "enabled": self.enabled,
            "disabled_reason": self.disabled_reason,
            "destructive": self.destructive,
        }


@dataclass(frozen=True)
class ErrorInfo:
    code: str
    headline: str
    detail: str = ""
    retryable: bool = False
    hint: str = ""
    path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "headline": self.headline,
            "detail": self.detail,
            "retryable": self.retryable,
            "hint": self.hint,
            "path": self.path,
        }


@dataclass(frozen=True)
class ScreenSpec:
    id: str
    title: str
    summary: str
    primary_title: str
    secondary_title: str = ""
    context_title: str = "Context"
    tabs: Tuple[TabSpec, ...] = ()
    spine_mode: str = "required"
    persist_key: str = ""
    default_split_ratio: float = 0.62
    min_primary_h: int = 8
    collapse_priority: Tuple[str, ...] = ("context", "secondary", "sidebar")

    def tab_for(self, tab_id: Optional[str]) -> str:
        if not self.tabs:
            return ""
        for tab in self.tabs:
            if tab.id == tab_id:
                return tab.id
        return self.tabs[0].id

    @property
    def storage_key(self) -> str:
        return self.persist_key or f"screen.{self.id}"


SCREEN_SPECS: Mapping[str, ScreenSpec] = {
    "home": ScreenSpec(
        id="home",
        title="Home",
        summary="Neural retrieval network, next actions, and workspace activity.",
        primary_title="Home",
        secondary_title="Activity",
        context_title="Station detail",
        tabs=(
            TabSpec("overview", "Overview", "ui_home"),
            TabSpec("activity", "Activity", "clock"),
        ),
    ),
    "retrieval": ScreenSpec(
        id="retrieval",
        title="Retrieval",
        summary="Ask a question, inspect candidates, scores, grounding, and trace.",
        primary_title="Retrieval",
        secondary_title="Explain",
        context_title="Candidate document",
        tabs=(
            TabSpec("query", "Query", "retrieval_search"),
            TabSpec("candidates", "Candidates", "neural_graph"),
            TabSpec("explain", "Explain", "retrieval_evidence"),
        ),
        default_split_ratio=0.62,
    ),
    "ingest": ScreenSpec(
        id="ingest",
        title="Ingest",
        summary="Queue sources, watch progress, and recover failed ingest items.",
        primary_title="Ingest queue",
        secondary_title="Sources",
        context_title="Source detail",
        tabs=(
            TabSpec("queue", "Queue", "ui_download"),
            TabSpec("sources", "Sources", "ui_folder"),
            TabSpec("chunks", "Chunks", "retrieval_chunk"),
        ),
    ),
    "index": ScreenSpec(
        id="index",
        title="Index",
        summary="Local index health, chunks, integrity, and rebuild controls.",
        primary_title="Index health",
        secondary_title="Chunks",
        context_title="Rebuild controls",
        tabs=(
            TabSpec("health", "Health", "retrieval_index"),
            TabSpec("chunks", "Chunks", "retrieval_chunk"),
            TabSpec("build", "Build", "ui_refresh"),
        ),
    ),
    "compiler": ScreenSpec(
        id="compiler",
        title="Compiler",
        summary="Compile stages, diagnostics, and output summary.",
        primary_title="Pipeline stages",
        secondary_title="Diagnostics",
        context_title="Diagnostic detail",
        tabs=(
            TabSpec("stages", "Stages", "ui_play"),
            TabSpec("diagnostics", "Diagnostics", "warning"),
            TabSpec("output", "Output", "ui_file"),
        ),
        spine_mode="optional",
    ),
    "train": ScreenSpec(
        id="train",
        title="Train",
        summary="Training run summary, checkpoints, logs, and retrieval attachment.",
        primary_title="Run summary",
        secondary_title="Checkpoints",
        context_title="Run detail",
        tabs=(
            TabSpec("runs", "Runs", "ui_play"),
            TabSpec("checkpoints", "Checkpoints", "ui_save"),
            TabSpec("logs", "Logs", "ui_file"),
        ),
        spine_mode="optional",
    ),
    "inspect": ScreenSpec(
        id="inspect",
        title="Inspect",
        summary="Explore sections, tensors, graph, tokenizer, and index data.",
        primary_title="Overview",
        secondary_title="Detail",
        context_title="Selection actions",
        tabs=(
            TabSpec("overview", "Overview", "ui_file"),
            TabSpec("index", "Index", "retrieval_index"),
            TabSpec("graph", "Graph", "neural_graph"),
        ),
        spine_mode="required",
    ),
    "run": ScreenSpec(
        id="run",
        title="Run",
        summary="Prompt composer, output stream, and retrieval context.",
        primary_title="Prompt and output",
        secondary_title="Parameters",
        context_title="Retrieval context",
        tabs=(
            TabSpec("prompt", "Prompt", "ui_terminal"),
            TabSpec("context", "Context", "retrieval_context"),
        ),
    ),
    "chat": ScreenSpec(
        id="chat",
        title="Chat",
        summary="Grounded conversation, citations, and retrieval scope.",
        primary_title="Conversation",
        secondary_title="Session list",
        context_title="Citations",
        tabs=(
            TabSpec("conversation", "Conversation", "ui_file"),
            TabSpec("citations", "Citations", "retrieval_evidence"),
        ),
    ),
    "plugins": ScreenSpec(
        id="plugins",
        title="Plugins",
        summary="Local plugins, trust state, permissions, and manifest details.",
        primary_title="Plugin list",
        secondary_title="Detail",
        context_title="Permissions",
        tabs=(
            TabSpec("installed", "Installed", "ui_folder"),
            TabSpec("available", "Available", "ui_download"),
        ),
        spine_mode="optional",
    ),
    "doctor": ScreenSpec(
        id="doctor",
        title="Doctor",
        summary="Local health checks, safe fixes, and retrieval diagnostics.",
        primary_title="Checks",
        secondary_title="Detail",
        context_title="Check evidence",
        tabs=(
            TabSpec("checks", "Checks", "success"),
            TabSpec("detail", "Detail", "ui_file"),
        ),
        spine_mode="optional",
    ),
    "settings": ScreenSpec(
        id="settings",
        title="Settings",
        summary="Searchable settings with impact, layers, and live preview.",
        primary_title="Settings",
        secondary_title="Detail",
        context_title="Impact",
        tabs=(
            TabSpec("retrieval", "Retrieval", "retrieval_search"),
            TabSpec("ui", "Interface", "ui_settings"),
            TabSpec("keys", "Keys", "ui_key"),
        ),
        spine_mode="optional",
    ),
    "onboarding": ScreenSpec(
        id="onboarding",
        title="Onboarding",
        summary="Local-first setup for project, retrieval preset, and theme.",
        primary_title="Setup",
        secondary_title="Preview",
        context_title="Why these defaults",
        tabs=(),
        spine_mode="hidden",
    ),
}

ROUTE_ALIASES: Mapping[str, str] = {
    "home": "home",
    "workspace": "home",
    "recent": "home",
    "retrieval": "retrieval",
    "query": "retrieval",
    "search": "retrieval",
    "ingest": "ingest",
    "corpus": "ingest",
    "index": "index",
    "compiler": "compiler",
    "compile": "compiler",
    "train": "train",
    "training": "train",
    "inspect": "inspect",
    "explorer": "inspect",
    "run": "run",
    "chat": "chat",
    "plugins": "plugins",
    "doctor": "doctor",
    "settings": "settings",
    "onboarding": "onboarding",
}

CANONICAL_ROUTES: Tuple[str, ...] = (
    "home",
    "compiler",
    "train",
    "inspect",
    "run",
    "chat",
    "plugins",
    "retrieval",
    "ingest",
    "index",
    "doctor",
    "settings",
    "onboarding",
)

ROUTE_SHORTCUTS: Mapping[str, int] = {
    "home": 1,
    "compiler": 2,
    "train": 3,
    "inspect": 4,
    "run": 5,
    "chat": 6,
    "plugins": 7,
    "retrieval": 8,
    "settings": 9,
}


def resolve_route(name: str) -> str:
    key = str(name or "").strip().lower()
    if key not in ROUTE_ALIASES:
        raise KeyError(
            f"Unknown route {name!r}; expected one of {', '.join(CANONICAL_ROUTES)}"
        )
    return ROUTE_ALIASES[key]


@dataclass(frozen=True)
class Notification:
    seq: int
    severity: Severity
    message: str
    code: str = ""
    target: str = ""
    sticky: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "severity": self.severity.value,
            "message": self.message,
            "code": self.code,
            "target": self.target,
            "sticky": self.sticky,
        }


@dataclass(frozen=True)
class UiEvent:
    kind: str
    source: str
    severity: Severity
    message: str
    code: Optional[str] = None
    target: Optional[Tuple[str, str]] = None
    progress: Optional[Tuple[Optional[float], Optional[str]]] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "source": self.source,
            "severity": self.severity.value,
            "message": self.message,
            "code": self.code,
            "target": list(self.target) if self.target else None,
            "progress": list(self.progress) if self.progress else None,
        }


@dataclass
class UiState:
    """Mutable headless state for one Studio shell session.

    The state object owns navigation, focus, pane geometry intent, tabs,
    independent scroll offsets per pane, overlays, and session theme/density.
    It never reads the wall clock; any clock text is injected.
    """

    version: int = 2
    screen: str = "home"
    station: str = "index"
    active_pane: str = "main"
    active_region: FocusRegion = FocusRegion.MAIN
    focus_target: str = "hero.station"
    overlay: OverlayKind = OverlayKind.NONE
    overlay_query: str = ""
    overlay_index: int = 0
    help_tab: int = 0
    help_search: str = ""
    modal_title: str = ""
    modal_message: str = ""
    modal_confirm_label: str = "Confirm"
    modal_destructive: bool = False
    modal_focus: int = 0
    pending_action: str = ""
    input_label: str = ""
    input_value: str = ""
    input_action: str = ""
    input_cursor: int = 0
    query_input: str = ""
    query_cursor: int = 0
    query_running: bool = False
    query_cancelled: bool = False
    query_ticks: int = 0
    query_debug: bool = False
    citations_visible: bool = True
    explain_visible: bool = True
    selected_candidate: int = 0
    selected_station_index: int = 5
    hero_list_view: bool = False
    screen_reader: bool = False
    ingest_paused: bool = False
    ingest_selected: int = 0
    index_stale_only: bool = False
    settings_query: str = ""
    settings_dirty: bool = False
    keymap_mode: str = "default"
    vim_submode: str = "normal"
    text_entry: str = ""
    pending_chord: str = ""
    ctrl_c_armed: bool = False
    quit_requested: bool = False
    sidebar_collapsed: bool = False
    sidebar_width: int = SIDEBAR_DEFAULT
    sidebar_overlay_open: bool = False
    context_visible: bool = True
    context_open: bool = False
    context_width: int = CONTEXT_DEFAULT
    split_ratio: float = 0.62
    split_collapsed: bool = False
    default_split_ratio: float = 0.62
    active_tabs: dict[str, str] = field(default_factory=dict)
    screen_focus: dict[str, str] = field(default_factory=dict)
    screen_selection: dict[str, int] = field(default_factory=dict)
    scroll: dict[str, Tuple[int, int]] = field(default_factory=dict)
    theme: str = "dark"
    density: str = "comfortable"
    ascii_mode: bool = False
    reduced_motion: bool = False
    no_color: bool = False
    color_tier: str = "auto"
    screen_reader_mode: bool = False
    mouse_enabled: bool = True
    status: StatusState = StatusState.READY
    transient_message: str = ""
    transient_is_error: bool = False
    clock: str = "09:41"
    profile: str = "local"
    project_name: str = ""
    project_path: str = ""
    model_target: str = ""
    notification_seq: int = 0
    notifications: list[Notification] = field(default_factory=list)
    toasts: list[Notification] = field(default_factory=list)
    notifications_read_seq: int = 0
    dragging_divider: str = ""
    drag_last_axis: int = 0
    hover_target: str = ""
    last_action: str = ""
    refocus_after_modal: str = ""
    saved_focus_regions: dict[str, str] = field(default_factory=dict)
    refresh_count: int = 0
    redraw_count: int = 0

    def active_tab_for(self, screen: Optional[str] = None) -> str:
        spec = SCREEN_SPECS.get(screen or self.screen) or SCREEN_SPECS["home"]
        return spec.tab_for(self.active_tabs.get(spec.id))

    def pane_scroll(self, pane_id: str) -> Tuple[int, int]:
        return self.scroll.get(pane_id, (0, 0))

    def set_pane_scroll(self, pane_id: str, x: int, y: int) -> None:
        self.scroll[pane_id] = (max(0, int(x)), max(0, int(y)))

    @property
    def unread_notifications(self) -> int:
        return sum(
            1 for item in self.notifications if item.seq > self.notifications_read_seq
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize persistent shell state (never secrets or transient data)."""

        return {
            "version": self.version,
            "screen": self.screen,
            "station": self.station,
            "active_pane": self.active_pane,
            "active_region": self.active_region.value,
            "focus_target": self.focus_target,
            "selected_station_index": self.selected_station_index,
            "selected_candidate": self.selected_candidate,
            "hero_list_view": self.hero_list_view,
            "keymap_mode": self.keymap_mode,
            "sidebar_collapsed": self.sidebar_collapsed,
            "sidebar_width": self.sidebar_width,
            "context_visible": self.context_visible,
            "context_open": self.context_open,
            "context_width": self.context_width,
            "split_ratio": self.split_ratio,
            "split_collapsed": self.split_collapsed,
            "default_split_ratio": self.default_split_ratio,
            "active_tabs": dict(self.active_tabs),
            "screen_focus": dict(self.screen_focus),
            "screen_selection": dict(self.screen_selection),
            "scroll": {
                str(key): [int(value[0]), int(value[1])]
                for key, value in self.scroll.items()
            },
            "theme": self.theme,
            "density": self.density,
            "last_action": self.last_action,
            "profile": self.profile,
            "project_name": self.project_name,
            "project_path": self.project_path,
            "model_target": self.model_target,
        }


@dataclass(frozen=True)
class DividerPlan:
    id: str
    orientation: str
    rect: Rect
    first_pane: str
    second_pane: str
    default_ratio: float
    min_first: int
    max_first: int
    collapsible: bool = True
    first_extent: int = 0

    def aria_label(self) -> str:
        if self.orientation == "horizontal":
            return (
                f"Resize {self.first_pane}, width {self.first_extent} cells, "
                f"range {self.min_first} to {self.max_first}"
            )
        return (
            f"Resize {self.first_pane}, height {self.first_extent} rows, "
            f"range {self.min_first} to {self.max_first}"
        )


@dataclass(frozen=True)
class PanePlan:
    id: str
    rect: Rect
    label: str
    region: str
    min_w: int = 0
    min_h: int = 0
    collapsed: bool = False
    scrollable: bool = True
    focus_order: Tuple[str, ...] = ()
    kind: str = "pane"
    priority: int = 0


@dataclass(frozen=True)
class LayoutPlan:
    cols: int
    rows: int
    breakpoint: Breakpoint
    density: DensityMode
    regions: Mapping[str, Rect]
    panes: Tuple[PanePlan, ...]
    overlays: Tuple[Rect, ...] = ()
    overlay_roles: Tuple[str, ...] = ()
    scrim: Rect = field(default_factory=Rect)
    dividers: Tuple[DividerPlan, ...] = ()
    tabs_rect: Rect = field(default_factory=Rect)
    gutter: int = 0
    too_small: bool = False
    message: str = ""
    show_rule: bool = False
    topbar_rows: int = 1
    spine_mode: str = "hidden"
    sidebar_mode: str = "hidden"
    context_mode: str = "hidden"
    secondary_collapsed: bool = False

    def region(self, name: str) -> Rect:
        return self.regions.get(name, Rect(0, 0, 0, 0))

    def pane(self, pane_id: str) -> Optional[PanePlan]:
        for item in self.panes:
            if item.id == pane_id:
                return item
        return None

    @property
    def main_rect(self) -> Rect:
        return self.region("main")

    @property
    def overlay_rect(self) -> Rect:
        return self.overlays[0] if self.overlays else Rect(0, 0, 0, 0)
