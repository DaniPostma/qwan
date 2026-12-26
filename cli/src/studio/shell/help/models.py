"""Pure-Python models for the Run 4 Studio help and inline docs system.

Standard library only.  No rendering, terminal, Rich, or Textual imports live
here so the models can be used by headless integration code and by tests that
inspect resolved cell output without a terminal.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Sequence, Union


class HelpTab(str, Enum):
    """Tabs of the Run 4 help overlay, in display order."""

    OVERVIEW = "overview"
    NAVIGATION = "navigation"
    SCREEN = "screen"
    COMMANDS = "commands"
    MOUSE_KEYS = "mouse_keys"

    @property
    def label(self) -> str:
        return {
            HelpTab.OVERVIEW: "Overview",
            HelpTab.NAVIGATION: "Navigation",
            HelpTab.SCREEN: "Screen",
            HelpTab.COMMANDS: "Commands",
            HelpTab.MOUSE_KEYS: "Mouse & Keys",
        }.get(self, self.value)

    @classmethod
    def ordered(cls) -> tuple["HelpTab", ...]:
        return (
            cls.OVERVIEW,
            cls.NAVIGATION,
            cls.SCREEN,
            cls.COMMANDS,
            cls.MOUSE_KEYS,
        )

    @classmethod
    def parse(cls, value: Any) -> "HelpTab":
        if isinstance(value, cls):
            return value
        text = str(value or "").strip().lower().replace("&", "").replace(" ", "_")
        aliases = {
            "mouse_keys": cls.MOUSE_KEYS,
            "mouseandkeys": cls.MOUSE_KEYS,
            "keys": cls.MOUSE_KEYS,
            "mouse": cls.MOUSE_KEYS,
            "overview": cls.OVERVIEW,
            "navigation": cls.NAVIGATION,
            "screen": cls.SCREEN,
            "commands": cls.COMMANDS,
        }
        return aliases.get(text, cls.OVERVIEW)


@dataclass(frozen=True)
class HelpEntry:
    """One keyboard binding or action reference (Run 3 compatible)."""

    action_id: str
    title: str
    keys: tuple[str, ...] = ()
    description: str = ""
    group: str = "Global"
    scope: str = "global"
    when: str = ""
    vim_only: bool = False

    @property
    def keys_label(self) -> str:
        return " / ".join(self.keys)

    @property
    def search_text(self) -> str:
        return " ".join(
            (self.title, self.action_id, self.keys_label, self.description, self.group)
        ).lower()

    @property
    def unbound(self) -> bool:
        """True when the action has no effective key in the active keymap."""

        return not any(str(key).strip() for key in self.keys)


@dataclass
class HelpSection:
    """A titled group of help entries (Run 3 compatible)."""

    title: str
    entries: list[HelpEntry] = field(default_factory=list)
    description: str = ""

    @property
    def rows(self) -> list[HelpEntry]:
        return self.entries


@dataclass
class HelpState:
    """Overlay state shared by the Run 3 and Run 4 help surfaces."""

    open: bool = False
    query: str = ""
    selected_index: int = 0
    scroll: int = 0
    tab: str = HelpTab.OVERVIEW.value
    detail_scroll: int = 0
    search_focused: bool = False
    scope: str = "all"
    loading: bool = False
    error: str = ""
    empty_reason: str = ""
    index_ready: bool = True
    tooltip_target: str = ""
    last_action: str = ""
    hit_count: int = 0

    @property
    def current_tab(self) -> HelpTab:
        return HelpTab.parse(self.tab)


@dataclass(frozen=True)
class TopicSection:
    """A titled block inside a help topic."""

    heading: str
    paragraphs: tuple[str, ...] = ()
    bullets: tuple[str, ...] = ()
    code: tuple[str, ...] = ()


@dataclass(frozen=True)
class DocsLink:
    """A local documentation link.  Never an external URL."""

    label: str
    path: str
    anchor: str = ""
    description: str = ""
    commands: tuple[str, ...] = ()

    @property
    def target(self) -> str:
        return f"{self.path}#{self.anchor}" if self.anchor else self.path

    @property
    def is_local(self) -> bool:
        return not self.path.startswith(("http://", "https://", "//"))

    @property
    def search_text(self) -> str:
        return " ".join((self.label, self.path, self.anchor, self.description)).lower()


@dataclass(frozen=True)
class HelpTopic:
    """A deep, offline help topic (domain concept, workflow, or reference)."""

    id: str
    title: str
    summary: str
    sections: tuple[TopicSection, ...] = ()
    tags: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    docs: tuple[DocsLink, ...] = ()
    category: str = "concept"

    @property
    def paragraphs(self) -> tuple[str, ...]:
        return tuple(p for section in self.sections for p in section.paragraphs)

    @property
    def search_text(self) -> str:
        parts: list[str] = [self.id, self.title, self.summary, self.category]
        parts.extend(self.tags)
        for section in self.sections:
            parts.append(section.heading)
            parts.extend(section.paragraphs)
            parts.extend(section.bullets)
            parts.extend(section.code)
        return " ".join(parts).lower()


@dataclass(frozen=True)
class ErrorHelp:
    """Error-code help mapping required by VB-071 / §8.5."""

    code: str
    title: str
    summary: str
    causes: tuple[str, ...] = ()
    fixes: tuple[str, ...] = ()
    docs: tuple[DocsLink, ...] = ()
    topics: tuple[str, ...] = ()
    cli_hint: str = ""

    @property
    def search_text(self) -> str:
        return " ".join(
            (
                self.code,
                self.title,
                self.summary,
                " ".join(self.causes),
                " ".join(self.fixes),
                self.cli_hint,
            )
        ).lower()


@dataclass(frozen=True)
class KeyHintSpec:
    """One derived inline key hint."""

    keys: tuple[str, ...]
    label: str
    action_id: str = ""
    priority: int = 50

    @property
    def keys_label(self) -> str:
        return " / ".join(self.keys)


@dataclass(frozen=True)
class ScreenHelp:
    """Per-screen summary plus derived key hints (3-5 hints present)."""

    screen_id: str
    title: str
    summary: str
    station: str = ""
    key_hints: tuple[KeyHintSpec, ...] = ()
    actions: tuple[HelpEntry, ...] = ()
    empty_guidance: str = ""
    related_topics: tuple[str, ...] = ()
    docs: tuple[DocsLink, ...] = ()

    @property
    def search_text(self) -> str:
        bits = [self.screen_id, self.title, self.summary, self.station, self.empty_guidance]
        bits.extend(h.label for h in self.key_hints)
        bits.extend(a.title for a in self.actions)
        return " ".join(bits).lower()


@dataclass(frozen=True)
class FlagHelp:
    flag: str
    argument: str = ""
    description: str = ""
    default: str = ""
    required: bool = False

    @property
    def usage(self) -> str:
        return f"{self.flag} {self.argument}".strip()


@dataclass(frozen=True)
class ArgumentHelp:
    name: str
    description: str
    required: bool = False
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class CommandHelp:
    """Help for a CLI command, shared by help, man pages, and parity hints."""

    name: str
    summary: str
    usage: str = ""
    description: str = ""
    aliases: tuple[str, ...] = ()
    subcommands: tuple[str, ...] = ()
    flags: tuple[FlagHelp, ...] = ()
    arguments: tuple[ArgumentHelp, ...] = ()
    examples: tuple[str, ...] = ()
    see_also: tuple[str, ...] = ()
    studio_route: str = ""
    category: str = "command"

    @property
    def invocation(self) -> str:
        return self.usage or f"qwan {self.name}"

    @property
    def search_text(self) -> str:
        bits = [self.name, self.summary, self.description, self.invocation, self.studio_route]
        bits.extend(self.aliases)
        bits.extend(self.subcommands)
        bits.extend(f"{f.flag} {f.argument} {f.description}" for f in self.flags)
        bits.extend(f"{a.name} {a.description}" for a in self.arguments)
        bits.extend(self.examples)
        return " ".join(bits).lower()


@dataclass(frozen=True)
class WidgetHelp:
    """Documented behavior for a Studio widget id from §5.2-§5.5."""

    widget_id: str
    name: str
    role: str
    accessible_summary: str
    description: str = ""
    states: tuple[str, ...] = ()
    keys: tuple[KeyHintSpec, ...] = ()
    mouse: tuple[str, ...] = ()
    palette_ids: tuple[str, ...] = ()
    topic_id: str = ""
    disabled_reason: str = ""
    section: str = "shell"

    @property
    def search_text(self) -> str:
        bits = [
            self.widget_id,
            self.name,
            self.role,
            self.accessible_summary,
            self.description,
            self.section,
            self.disabled_reason,
        ]
        bits.extend(self.states)
        bits.extend(self.mouse)
        bits.extend(self.palette_ids)
        bits.extend(f"{h.keys_label} {h.label}" for h in self.keys)
        return " ".join(bits).lower()


@dataclass(frozen=True)
class TooltipSpec:
    """Supplementary tooltip content.  Never the sole discovery route."""

    target_id: str
    title: str
    body: str
    keyboard_route: str = ""
    topic_id: str = ""
    widget_id: str = ""
    disabled: bool = False
    disabled_reason: str = ""
    delay_ms: int = 500

    @property
    def display_text(self) -> str:
        if self.disabled and self.disabled_reason:
            return f"{self.title} (disabled: {self.disabled_reason})"
        return self.title

    @property
    def search_text(self) -> str:
        return " ".join(
            (
                self.target_id,
                self.title,
                self.body,
                self.keyboard_route,
                self.topic_id,
                self.disabled_reason,
            )
        ).lower()


@dataclass
class TooltipState:
    """Transient visible tooltip state; not focus-trapping."""

    visible: bool = False
    target_id: str = ""
    title: str = ""
    body: str = ""
    keyboard_route: str = ""
    topic_id: str = ""
    disabled: bool = False
    disabled_reason: str = ""
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    hover_started_ms: Optional[int] = None
    shown_at_ms: Optional[int] = None
    trigger: str = "hover"
    dismiss_on_move: bool = True

    def rect_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.width, self.height)


@dataclass(frozen=True)
class WhatsThisTarget:
    """A selectable region in "what is this?" mode."""

    target_id: str
    title: str
    description: str
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    widget_id: str = ""
    topic_id: str = ""
    palette_id: str = ""
    key_route: str = ""
    category: str = "widget"

    def contains(self, x: int, y: int) -> bool:
        return (
            self.width > 0
            and self.height > 0
            and self.x <= x < self.x + self.width
            and self.y <= y < self.y + self.height
        )

    @property
    def search_text(self) -> str:
        return " ".join(
            (self.target_id, self.title, self.description, self.widget_id, self.topic_id, self.category)
        ).lower()


@dataclass(frozen=True)
class CommandRoute:
    """A Studio palette/command route derived from the shared command schema."""

    route_id: str
    title: str
    description: str = ""
    keys: tuple[str, ...] = ()
    category: str = "Help"
    cli_equivalent: str = ""
    disabled_reason: str = ""
    destructive: bool = False

    @property
    def search_text(self) -> str:
        return " ".join(
            (self.route_id, self.title, self.description, " ".join(self.keys), self.category, self.cli_equivalent)
        ).lower()


@dataclass(frozen=True)
class HelpSearchResult:
    """One ranked hit in the searchable help index."""

    kind: str
    id: str
    title: str
    snippet: str = ""
    score: float = 0.0
    action_id: str = ""
    payload: Any = None

    @property
    def label(self) -> str:
        return f"{self.kind}: {self.title}"


@dataclass(frozen=True)
class MouseEvent:
    """Normalized pointer event consumed by help controllers."""

    x: int = 0
    y: int = 0
    action: str = "press"
    button: str = "left"
    modifiers: tuple[str, ...] = ()
    target: str = ""

    @property
    def is_click(self) -> bool:
        return self.action in ("press", "click")

    @property
    def is_move(self) -> bool:
        return self.action in ("move", "hover")

    @property
    def is_scroll(self) -> bool:
        return self.action in ("scroll_up", "scroll_down")


class HelpAction(str, Enum):
    """Named help commands shared by the keyboard and mouse routes."""

    OPEN = "help.open"
    CLOSE = "help.close"
    TOGGLE = "help.toggle"
    NEXT_TAB = "help.tab.next"
    PREV_TAB = "help.tab.prev"
    TAB_1 = "help.tab.overview"
    TAB_2 = "help.tab.navigation"
    TAB_3 = "help.tab.screen"
    TAB_4 = "help.tab.commands"
    TAB_5 = "help.tab.mouse_keys"
    FOCUS_SEARCH = "help.search.focus"
    BLUR_SEARCH = "help.search.blur"
    CLEAR_SEARCH = "help.search.clear"
    NEXT = "help.item.next"
    PREV = "help.item.prev"
    PAGE_DOWN = "help.page.down"
    PAGE_UP = "help.page.up"
    HOME = "help.item.first"
    END = "help.item.last"
    ACTIVATE = "help.item.open"
    BACK = "help.item.back"
    COPY_PATH = "help.docs.copy_path"
    WHATS_THIS = "help.whats_this"
    WHATS_THIS_TOGGLE = "help.whats_this.toggle"
    TOOLTIP_DISMISS = "help.tooltip.dismiss"
    HELP_FOR = "help.for"
    RETRY = "help.retry"


@dataclass(frozen=True)
class HelpHitRegion:
    """A rectangular mouse target registered by a help renderer."""

    kind: str
    rect: tuple[int, int, int, int]
    payload: Any = ""
    label: str = ""

    def contains(self, x: int, y: int) -> bool:
        rx, ry, rw, rh = self.rect
        return rw > 0 and rh > 0 and rx <= x < rx + rw and ry <= y < ry + rh


def clip_lines(lines: Sequence[str], scroll: int, height: int) -> list[str]:
    """Return a window of *lines* starting at *scroll* with at most *height*."""

    if height <= 0:
        return []
    start = max(0, min(int(scroll), max(0, len(lines) - 1)))
    return list(lines[start : start + height])


def clamp_index(index: int, length: int) -> int:
    if length <= 0:
        return 0
    return max(0, min(int(index), length - 1))


def normalize_key(key: Any) -> str:
    """Normalize a keyboard event or token to a displayable key string."""

    if isinstance(key, str):
        text = key.strip()
        if not text:
            return ""
        aliases = {
            "escape": "Esc",
            "esc": "Esc",
            "return": "Enter",
            "enter": "Enter",
            "space": "Space",
            " ": "Space",
            "tab": "Tab",
            "backtab": "Shift-Tab",
            "shift+tab": "Shift-Tab",
            "up": "Up",
            "down": "Down",
            "left": "Left",
            "right": "Right",
            "pageup": "PageUp",
            "pagedown": "PageDown",
            "home": "Home",
            "end": "End",
            "backspace": "Backspace",
            "delete": "Delete",
        }
        lowered = text.lower()
        if lowered in aliases:
            return aliases[lowered]
        if lowered.startswith("ctrl+") or lowered.startswith("ctrl-"):
            return "Ctrl-" + text.split("+", 1)[-1].split("-", 1)[-1].upper()
        if lowered.startswith("alt+") or lowered.startswith("alt-"):
            return "Alt-" + text.split("+", 1)[-1].split("-", 1)[-1].upper()
        if lowered.startswith("shift+") or lowered.startswith("shift-"):
            rest = text.split("+", 1)[-1].split("-", 1)[-1]
            if len(rest) == 1:
                return rest.upper()
            return "Shift-" + rest.upper()
        if lowered.startswith("f") and lowered[1:].isdigit():
            return "F" + lowered[1:]
        return text
    name = getattr(key, "key", None)
    if name is not None:
        mods: list[str] = []
        for attr, label in (("ctrl", "Ctrl"), ("alt", "Alt"), ("shift", "Shift")):
            if getattr(key, attr, False):
                mods.append(label)
        base = normalize_key(str(name))
        if mods and base:
            if mods == ["Shift"] and len(base) == 1:
                return base.upper()
            return "-".join(mods + [base])
        return base
    return ""


def normalize_mouse(event: Any) -> MouseEvent:
    """Coerce a host mouse event into a :class:`MouseEvent`."""

    if isinstance(event, MouseEvent):
        return event
    action = str(getattr(event, "action", "") or "press").lower()
    button = str(getattr(event, "button", "") or "left").lower()
    if action in ("mouse_down", "click"):
        action = "press"
    elif action in ("mouse_up",):
        action = "release"
    elif action in ("mouse_move",):
        action = "move"
    elif action in ("mouse_scroll_up",):
        action = "scroll_up"
    elif action in ("mouse_scroll_down",):
        action = "scroll_down"
    mods: list[str] = []
    for attr in ("shift", "ctrl", "alt"):
        if getattr(event, attr, False):
            mods.append(attr)
    return MouseEvent(
        x=int(getattr(event, "x", 0) or 0),
        y=int(getattr(event, "y", 0) or 0),
        action=action,
        button=button,
        modifiers=tuple(mods),
        target=str(getattr(event, "target", "") or ""),
    )


@dataclass(frozen=True)
class HelpFooterHint:
    key: str
    label: str


def footer_hints() -> tuple[tuple[str, str], ...]:
    """Default footer hints for the help overlay."""

    return (
        ("Up/Down", "scroll"),
        ("/", "filter"),
        ("Esc", "close"),
    )


__all__ = [
    "ArgumentHelp",
    "CommandHelp",
    "CommandRoute",
    "DocsLink",
    "ErrorHelp",
    "FlagHelp",
    "HelpAction",
    "HelpEntry",
    "HelpFooterHint",
    "HelpHitRegion",
    "HelpSearchResult",
    "HelpSection",
    "HelpState",
    "HelpTab",
    "HelpTopic",
    "KeyHintSpec",
    "MouseEvent",
    "ScreenHelp",
    "TooltipSpec",
    "TooltipState",
    "TopicSection",
    "WhatsThisTarget",
    "WidgetHelp",
    "clamp_index",
    "clip_lines",
    "footer_hints",
    "normalize_key",
    "normalize_mouse",
]
