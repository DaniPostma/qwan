"""Deep, offline help topic library with deterministic search and rendering."""

from __future__ import annotations

from typing import Iterable, Optional, Sequence

from .glyphs import wrap
from .models import DocsLink, HelpTopic, TopicSection
from .network_topics import RETRIEVAL_NETWORK_TOPICS, RETRIEVAL_STATIONS, station_for


def _topic(
    topic_id: str,
    title: str,
    summary: str,
    sections: tuple[TopicSection, ...],
    *,
    tags: tuple[str, ...],
    related: tuple[str, ...] = (),
    docs: tuple[DocsLink, ...] = (),
    category: str = "concept",
) -> HelpTopic:
    return HelpTopic(
        id=topic_id,
        title=title,
        summary=summary,
        sections=sections,
        tags=tags,
        related=related,
        docs=docs,
        category=category,
    )


CORE_TOPICS: tuple[HelpTopic, ...] = (
    _topic(
        "getting_started",
        "Getting started",
        "Create a project, compile a model, and open Studio without leaving the terminal.",
        (
            TopicSection(
                heading="First run",
                paragraphs=(
                    "Initialise a local project, compile a model spec, and open the Studio "
                    "workbench. All state stays in project and user config directories.",
                ),
                code=(
                    "qwan init demo",
                    "qwan compile model.qwan -o out/model.qbin",
                    "qwan studio out/model.qbin",
                ),
            ),
            TopicSection(
                heading="Navigation basics",
                bullets=(
                    "Alt-1..Alt-9 or g chords switch screens; Ctrl-K opens the command palette.",
                    "? or F1 opens this help overlay on every screen; Esc closes overlays.",
                    "Ctrl-B toggles the sidebar; Ctrl-\\ toggles the context panel.",
                ),
            ),
        ),
        tags=("start", "quickstart", "project", "compile", "studio"),
        related=("qbin", "retrieval_network", "keyboard"),
        docs=(
            DocsLink("Getting started", "docs/getting-started.md", commands=("qwan init", "qwan studio")),
            DocsLink("CLI reference", "docs/cli-reference.md"),
        ),
        category="guide",
    ),
    _topic(
        "keyboard",
        "Keyboard and keymaps",
        "Live keymap resolution, default and vim modes, protected keys, and remapping.",
        (
            TopicSection(
                heading="Resolution order",
                paragraphs=(
                    "Keys resolve from modal scope, then text-entry capture, then screen scope, "
                    "mode scope (default or vim), global scope, and built-in defaults. Ctrl-K, F1, "
                    "Ctrl-Q, Ctrl-C and Esc stay reserved inside text fields.",
                ),
                bullets=(
                    "Every binding has a palette action; no action is vim-only.",
                    "? opens help outside text inputs; '/' focuses the help filter when open.",
                    "Help overlay tabs switch with Ctrl-PageUp/Ctrl-PageDown or [ and ].",
                ),
            ),
            TopicSection(
                heading="Remapping",
                paragraphs=(
                    "Remap keys in Settings or config. The help overlay and inline hint bar "
                    "are derived from the live effective keymap, so remaps and unbinds appear "
                    "immediately and unbound actions show their palette route.",
                ),
                code=("qwan config get keys", "qwan config set keys.list.up k"),
            ),
        ),
        tags=("keys", "keyboard", "vim", "keymap", "remap", "shortcuts"),
        related=("mouse", "getting_started", "palette"),
        docs=(
            DocsLink("Keybindings spec", "docs/spec/cli-keybinds.md"),
            DocsLink("Configuration guide", "docs/guides/config.md", commands=("qwan config",)),
        ),
    ),
    _topic(
        "mouse",
        "Mouse controls",
        "Pointer equivalents for rows, tabs, scrollbars, dividers, and help hit targets.",
        (
            TopicSection(
                heading="What the mouse can do",
                bullets=(
                    "Click rows and tabs to focus or activate them (full-row targets).",
                    "Wheel scrolls lists and help detail panes when not in a text field.",
                    "Click a help tab or the search field; click a topic or command result.",
                    "Hover a widget for 500 ms to show its tooltip; Esc or moving dismisses it.",
                ),
                paragraphs=(
                    "Every pointer action has a keyboard and palette equivalent. Mouse capture "
                    "can be disabled with ui.mouse=false or --no-mouse; function is unchanged.",
                ),
            ),
        ),
        tags=("mouse", "pointer", "click", "hover", "wheel", "tooltip"),
        related=("keyboard", "tooltips", "help_overlay"),
        docs=(DocsLink("Layout and pointer spec", "docs/spec/cli-layout.md"),),
    ),
    _topic(
        "palette",
        "Command palette",
        "Ctrl-K opens every command, screen, and help route with search and disabled reasons.",
        (
            TopicSection(
                heading="Using the palette",
                paragraphs=(
                    "The palette groups results by Recent, Screen, Project, Build, Retrieval, "
                    "Run, Inspect, Plugins, and Help. Disabled commands show a reason and never "
                    "run. Destructive commands confirm before acting.",
                ),
                bullets=(
                    "Empty query shows Recent, Go, and Help routes.",
                    "Type ':' outside inputs to open command mode prefixed with ':'.",
                    "Help routes include Help: Overview, Search topics, What is this?, Commands, Docs, About.",
                ),
            ),
        ),
        tags=("palette", "commands", "ctrl-k", "search"),
        related=("keyboard", "help_overlay", "commands"),
        docs=(DocsLink("CLI reference", "docs/cli-reference.md"),),
    ),
    _topic(
        "help_overlay",
        "Help overlay",
        "Tabs Overview, Navigation, Screen, Commands, and Mouse & Keys with live keymap.",
        (
            TopicSection(
                heading="Tabs",
                bullets=(
                    "Overview: what Studio is, active keymap, search entry, and domain term definitions.",
                    "Navigation: screen routes and how to move between regions.",
                    "Screen: summary and 3-5 live key hints for the current screen.",
                    "Commands: palette schema with effective keys and CLI equivalents.",
                    "Mouse & Keys: pointer actions, tooltips, and the full live binding list.",
                ),
                paragraphs=(
                    "Press '/' to filter, Ctrl-PageUp/PageDown or [ ] to switch tabs, Enter to open "
                    "a detail, Backspace to return, Esc to close and restore focus. Help never runs "
                    "destructive actions. Unbound actions show their palette route.",
                ),
            ),
        ),
        tags=("help", "overlay", "tabs", "search", "filter", "what-is-this"),
        related=("keyboard", "mouse", "tooltips", "palette"),
        docs=(
            DocsLink("Studio design spec", "docs/spec/studio-design.md", anchor="86-help-and-discoverability"),
            DocsLink("Keybindings spec", "docs/spec/cli-keybinds.md"),
        ),
    ),
    _topic(
        "tooltips",
        "Tooltips",
        "Supplementary hover cards that appear after 500 ms and never trap focus or hide errors.",
        (
            TopicSection(
                heading="Behaviour",
                bullets=(
                    "Appears after a 500 ms hover delay; move or Esc or click-away dismisses.",
                    "Never covers the focused control's focus ring and never traps focus.",
                    "Disabled targets show the reason when present; errors use banners/panels.",
                    "Keyboard route always exists: ?/F1, Help detail, palette description.",
                ),
            ),
        ),
        tags=("tooltip", "popover", "hover", "delay", "accessibility"),
        related=("mouse", "help_overlay", "keyboard"),
        docs=(DocsLink("Studio design spec", "docs/spec/studio-design.md"),),
    ),
    _topic(
        "what_is_this",
        "What is this? mode",
        "Inspect any widget, row, or indicator to open its contextual help card.",
        (
            TopicSection(
                heading="Using what-is-this",
                paragraphs=(
                    "Start the mode from the palette ('Help: What is this?') or from a focused item. "
                    "Move with Tab/arrows or hover with the mouse, then Enter or click to open a "
                    "help card describing the target, its states, keys, and palette actions.",
                ),
                bullets=(
                    "Esc cancels or dismisses the card; Backspace returns to the previous card.",
                    "Every target has a keyboard and mouse route.",
                    "Cards link to deep topics and local docs paths.",
                ),
            ),
        ),
        tags=("what-is-this", "inspect", "help", "context"),
        related=("help_overlay", "tooltips", "keyboard"),
        docs=(DocsLink("Studio design spec", "docs/spec/studio-design.md"),),
    ),
    _topic(
        "commands",
        "CLI commands",
        "qwan and qwan-studio commands, flags, exit codes, and their Studio equivalents.",
        (
            TopicSection(
                heading="Common commands",
                bullets=(
                    "qwan init <name> creates a local project; qwan compile builds a qbin artifact.",
                    "qwan train and qwan chat run local training and grounded conversation.",
                    "qwan studio opens the Studio workbench; qwan-studio is the installed entry point.",
                    "qwan doctor checks local environment, permissions, and retrieval health.",
                    "qwan help [topic] and qwan help commands expose this help from the shell.",
                ),
                code=(
                    "qwan --help",
                    "qwan help topics",
                    "qwan help commands",
                    "qwan-studio --help",
                ),
            ),
        ),
        tags=("commands", "cli", "qwan-studio", "flags", "exit-codes"),
        related=("getting_started", "palette", "help_overlay"),
        docs=(
            DocsLink("CLI reference", "docs/cli-reference.md", commands=("qwan help",)),
            DocsLink("Command spec", "docs/spec/cli-commands.md"),
        ),
        category="reference",
    ),
    _topic(
        "config",
        "Configuration and state",
        "Local config keys, state paths, theme, density, mouse, and keymap settings.",
        (
            TopicSection(
                heading="Where settings live",
                paragraphs=(
                    "Studio reads project config then user config then environment values. "
                    "Help About shows the active theme, density, color tier, ASCII mode, motion, "
                    "and config/state paths.",
                ),
                bullets=(
                    "ui.mouse=false disables mouse capture without losing any function.",
                    "keys.* remaps are reflected live in help and hints.",
                    "qwan config get/set/list read and write the same settings as Studio.",
                ),
                code=("qwan config list", "qwan config set ui.theme qwan-dark", "qwan config get ui.density"),
            ),
        ),
        tags=("config", "settings", "paths", "theme", "density", "mouse"),
        related=("keyboard", "mouse", "accessibility"),
        docs=(
            DocsLink("Configuration guide", "docs/guides/config.md", commands=("qwan config",)),
            DocsLink("Settings spec", "docs/spec/settings.md"),
        ),
    ),
    _topic(
        "accessibility",
        "Accessibility and fallbacks",
        "All screens work in monochrome, 16-color ANSI, NO_COLOR, ASCII, and narrow widths.",
        (
            TopicSection(
                heading="Non-colour cues",
                bullets=(
                    "Status and errors use glyph plus word (for example 'error[CODE]').",
                    "Selection uses an active bar plus bold; focus uses a ring plus weight.",
                    "Disabled controls show '(disabled)' and a reason in text.",
                    "ASCII mode replaces box/arrow glyphs with ASCII equivalents; no information is lost.",
                ),
                paragraphs=(
                    "Reduced motion is honoured; no terminal blink is emitted. Content wraps "
                    "instead of truncating state words or error codes.",
                ),
            ),
        ),
        tags=("accessibility", "ascii", "mono", "ansi16", "no-color", "contrast"),
        related=("config", "keyboard", "help_overlay"),
        docs=(
            DocsLink("Theme spec", "docs/spec/cli-theme.md"),
            DocsLink("Output spec", "docs/spec/cli-output.md"),
        ),
    ),
    _topic(
        "errors",
        "Errors and recovery",
        "How Studio names errors, shows causes and safe fixes, and keeps work recoverable.",
        (
            TopicSection(
                heading="Error shape",
                paragraphs=(
                    "Errors show a glyph, a code such as error[E_INDEX_LOCKED], the affected object, "
                    "cause, and safe next action. Integrity errors never offer silent ignore; "
                    "permission and disk errors state whether partial writes were prevented.",
                ),
                bullets=(
                    "Every error code has a help topic (open it from the error panel or 'qwan help error CODE').",
                    "Details can be copied with secrets redacted.",
                    "Cancellation is a state, not an error panel.",
                ),
            ),
        ),
        tags=("error", "errors", "recovery", "codes", "integrity"),
        related=("retrieval_network", "local_privacy", "troubleshooting"),
        docs=(DocsLink("Troubleshooting", "docs/guides/troubleshooting.md", commands=("qwan doctor",)),),
        category="reference",
    ),
    _topic(
        "troubleshooting",
        "Troubleshooting",
        "Fast local checks for environment, permissions, index locks, and artifact integrity.",
        (
            TopicSection(
                heading="Start with Doctor",
                paragraphs=(
                    "Run qwan doctor or open the Doctor screen. It reports environment, config, "
                    "permissions, artifact integrity, and retrieval dependencies with safe actions.",
                ),
                bullets=(
                    "E_INDEX_LOCKED: another local process holds the index; wait or inspect the lock owner.",
                    "E_INTEGRITY: verify the artifact and recompile; never continue on a checksum mismatch.",
                    "E_THEME_CONTRAST / E_THEME_INVALID: choose a built-in theme; no raw colors are accepted.",
                ),
                code=("qwan doctor", "qwan inspect out/model.qbin"),
            ),
        ),
        tags=("troubleshooting", "doctor", "fix", "error", "lock", "integrity"),
        related=("errors", "stale_index", "rebuild"),
        docs=(
            DocsLink("Troubleshooting guide", "docs/guides/troubleshooting.md", commands=("qwan doctor",)),
            DocsLink("FAQ", "docs/faq.md"),
        ),
        category="guide",
    ),
)


def _dedupe(topics: Iterable[HelpTopic]) -> tuple[HelpTopic, ...]:
    seen: set[str] = set()
    out: list[HelpTopic] = []
    for topic in topics:
        if topic.id in seen:
            continue
        seen.add(topic.id)
        out.append(topic)
    return tuple(out)


TOPIC_LIBRARY: tuple[HelpTopic, ...] = _dedupe(CORE_TOPICS + RETRIEVAL_NETWORK_TOPICS)


def all_topics() -> tuple[HelpTopic, ...]:
    return TOPIC_LIBRARY


def topic_ids() -> tuple[str, ...]:
    return tuple(t.id for t in TOPIC_LIBRARY)


def find_topic(topic_id: str) -> Optional[HelpTopic]:
    key = str(topic_id or "").strip().lower()
    if not key:
        return None
    for topic in TOPIC_LIBRARY:
        if topic.id == key:
            return topic
    slug = key.replace(" ", "_").replace("-", "_")
    for topic in TOPIC_LIBRARY:
        if topic.id == slug or topic.title.lower() == key:
            return topic
    station = station_for(key)
    if station is not None:
        return find_topic(station.topic_id)
    return None


def related_topics(topic: HelpTopic) -> list[HelpTopic]:
    out: list[HelpTopic] = []
    for rel in topic.related:
        found = find_topic(rel)
        if found is not None and found.id != topic.id:
            out.append(found)
    return out


DOMAIN_TERMS: tuple[tuple[str, str, str], ...] = (
    ("qbin", "qbin", "Local binary container for compiled models, tensors, and metadata."),
    ("corpus", "corpus", "The local collection of sources and chunks retrieval searches."),
    ("chunk", "chunk", "A bounded passage of text with source path and character offsets."),
    ("embedding", "embedding", "A numeric vector representing text meaning, computed locally."),
    ("hybrid retrieval", "hybrid_retrieval", "Fusing keyword and embedding search into one ranked list."),
    ("rag", "rag", "Retrieval-augmented generation: answering with cited local passages."),
    ("adapter", "adapter", "A local connector to a model format or retrieval backend."),
    ("trace", "trace", "Ordered local stage record with counts and durations for a query."),
)


def define_term(term: str) -> Optional[tuple[str, str, str]]:
    """Return (term, topic_id, plain-language definition) for a domain term."""

    key = str(term or "").strip().lower()
    for name, topic_id, definition in DOMAIN_TERMS:
        if key == name or key == topic_id:
            return (name, topic_id, definition)
    return None


def domain_definition_lines(width: int = 72, glyphs_ellipsis: str = "…") -> list[str]:
    lines: list[str] = []
    for name, _topic_id, definition in DOMAIN_TERMS:
        text = f"{name}: {definition}"
        lines.extend(wrap(text, max(20, width), max_lines=3))
    return lines


def render_topic_lines(
    topic: HelpTopic,
    *,
    width: int = 76,
    include_related: bool = True,
    docs_paths: Optional[Sequence[DocsLink]] = None,
) -> list[str]:
    """Plain text rendering of a topic at *width* cells."""

    w = max(24, int(width))
    lines: list[str] = [topic.title]
    if topic.summary:
        lines.extend(wrap(topic.summary, w))
    lines.append("")
    for section in topic.sections:
        lines.append(section.heading)
        lines.append("-" * min(w, max(4, len(section.heading) + 2)))
        for para in section.paragraphs:
            lines.extend(wrap(para, w))
            lines.append("")
        for bullet in section.bullets:
            wrapped = wrap(bullet, max(10, w - 2))
            if wrapped:
                lines.append(f"- {wrapped[0]}")
                for extra in wrapped[1:]:
                    lines.append(f"  {extra}")
        if section.code:
            for code in section.code:
                lines.extend(wrap(f"  {code}", w))
            lines.append("")
    if topic.tags:
        lines.extend(wrap("Tags: " + ", ".join(topic.tags), w))
    if include_related and topic.related:
        lines.extend(wrap("Related: " + ", ".join(topic.related), w))
    docs = tuple(docs_paths) if docs_paths is not None else topic.docs
    if docs:
        lines.append("Local docs:")
        for link in docs:
            lines.append(f"  - {link.label}: {link.target}")
    return lines


def docs_exists_hint(path: str, *, base: Optional[str] = None) -> bool:
    """Best-effort local existence check used by renderers (does not import os)."""

    import os

    if not path or path.startswith(("http://", "https://", "//")):
        return False
    root = base or os.getcwd()
    return os.path.isfile(os.path.join(root, path))


__all__ = [
    "CORE_TOPICS",
    "DOMAIN_TERMS",
    "RETRIEVAL_STATIONS",
    "TOPIC_LIBRARY",
    "all_topics",
    "define_term",
    "docs_exists_hint",
    "domain_definition_lines",
    "find_topic",
    "related_topics",
    "render_topic_lines",
    "topic_ids",
]
