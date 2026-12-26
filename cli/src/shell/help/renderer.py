"""Rich renderer and plain fallback for QWAN shell help.

The renderer produces rounded, colored panels for commands, topics and the
no-argument overview, with width-aware wrapping.  It degrades gracefully:

* if Rich is unavailable, or the caller forces plain output, a width-aware
  ASCII renderer is used instead;
* ``color=False`` renders Rich layout with styling disabled and strips any
  residual ANSI sequences;
* unknown targets render a helpful did-you-mean panel.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any, Optional, Union

from .model import (
    CommandSpec,
    Example,
    FlagSpec,
    HelpSection,
    PositionalSpec,
    TopicSpec,
)
from .overview import Overview, build_overview
from .registry import HelpRegistry, get_default_registry
from .suggest import format_did_you_mean
from .text import (
    normalize_width,
    strip_ansi,
    terminal_width,
    truncate_text,
    visible_width,
    wrap_paragraphs,
)

try:  # Rich is part of the CLI stack; keep a plain fallback for minimal hosts.
    from rich import box as _box
    from rich.console import Console as _RichConsole
    from rich.console import Group as _RichGroup
    from rich.markdown import Markdown as _RichMarkdown
    from rich.panel import Panel as _RichPanel
    from rich.table import Table as _RichTable
    from rich.text import Text as _RichText

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover - exercised only when Rich is absent
    _box = None  # type: ignore[assignment]
    _RichConsole = None  # type: ignore[assignment]
    _RichGroup = None  # type: ignore[assignment]
    _RichMarkdown = None  # type: ignore[assignment]
    _RichPanel = None  # type: ignore[assignment]
    _RichTable = None  # type: ignore[assignment]
    _RichText = None  # type: ignore[assignment]
    RICH_AVAILABLE = False

__all__ = [
    "RICH_AVAILABLE",
    "HelpTheme",
    "DEFAULT_THEME",
    "build_renderable",
    "build_command_renderable",
    "build_topic_renderable",
    "build_overview_renderable",
    "build_not_found_renderable",
    "render_to_string",
    "render_help",
    "print_help",
    "plain_help_text",
]


@dataclass(frozen=True)
class HelpTheme:
    """Semantic style roles used by the Rich renderer.

    Styles are Rich style strings so hosts can retheme help output without
    editing this module (for example to consume shell palette tokens).
    """

    heading: str = "bold cyan"
    title: str = "bold bright_cyan"
    summary: str = "italic"
    command: str = "bold bright_cyan"
    flag: str = "bold green"
    metavar: str = "yellow"
    accent: str = "cyan"
    border: str = "bright_blue"
    muted: str = "dim"
    tip: str = "yellow"
    warning: str = "bold yellow"
    error: str = "bold red"
    suggestion: str = "bold green"


DEFAULT_THEME = HelpTheme()


# ---------------------------------------------------------------------------
# Rich building blocks
# ---------------------------------------------------------------------------
def _theme(theme: Optional[HelpTheme]) -> HelpTheme:
    return theme if theme is not None else DEFAULT_THEME


def _rich_text(value: Any = "", style: str = "") -> Any:
    return _RichText(str(value), style=style)


def _panel(title: str, renderable: Any, theme: HelpTheme, *, border_style: Optional[str] = None) -> Any:
    return _RichPanel(
        renderable,
        title=_RichText(title, style=theme.heading),
        title_align="left",
        border_style=border_style or theme.border,
        box=_box.ROUNDED,
        padding=(0, 1),
        expand=True,
    )


def _header_panel(
    eyebrow: str,
    heading: str,
    summary: str,
    theme: HelpTheme,
    *,
    extras: tuple[str, ...] = (),
    deprecated: Optional[str] = None,
) -> Any:
    text = _RichText()
    if eyebrow:
        text.append(eyebrow.upper(), style=theme.accent)
        text.append("\n")
    text.append(heading, style=theme.command)
    if extras:
        text.append("\n")
        for index, extra in enumerate(extras):
            if index:
                text.append("  ·  ", style=theme.muted)
            text.append(extra, style=theme.muted)
    if deprecated:
        text.append("\n")
        text.append("Deprecated: ", style=theme.warning)
        text.append(deprecated, style=theme.warning)
    if summary:
        text.append("\n\n")
        text.append(summary, style=theme.summary)
    return _panel(eyebrow or "Help", text, theme, border_style=theme.accent)


def _rich_args_table(arguments: tuple[PositionalSpec, ...], theme: HelpTheme) -> Any:
    table = _RichTable(
        box=_box.SIMPLE,
        show_header=True,
        header_style=theme.heading,
        expand=True,
        padding=(0, 1),
    )
    table.add_column("Argument", style=theme.accent, overflow="fold")
    table.add_column("Type", style=theme.metavar, overflow="fold")
    table.add_column("Required", style=theme.muted, overflow="fold")
    table.add_column("Default", style=theme.muted, overflow="fold")
    table.add_column("Description", overflow="fold", ratio=2)
    for item in arguments:
        if item.hidden:
            continue
        table.add_row(
            _RichText(item.syntax, style=theme.accent),
            _RichText(item.type_label, style=theme.metavar),
            _RichText(item.required_label, style=theme.muted),
            _RichText(item.default_text, style=theme.muted),
            _RichText(item.description_with_choices()),
        )
    return table


def _flag_cell(item: FlagSpec, theme: HelpTheme) -> Any:
    text = _RichText()
    for index, name in enumerate(item.names):
        if index:
            text.append(", ", style=theme.muted)
        text.append(name, style=theme.flag)
    if item.takes_value:
        text.append(" ")
        text.append(item.metavar, style=theme.metavar)
    return text


def _rich_flags_table(flags: tuple[FlagSpec, ...], theme: HelpTheme) -> Any:
    table = _RichTable(
        box=_box.SIMPLE,
        show_header=True,
        header_style=theme.heading,
        expand=True,
        padding=(0, 1),
    )
    table.add_column("Flag", overflow="fold")
    table.add_column("Type", style=theme.metavar, overflow="fold")
    table.add_column("Default", style=theme.muted, overflow="fold")
    table.add_column("Env", style=theme.accent, overflow="fold")
    table.add_column("Description", overflow="fold", ratio=2)
    for item in flags:
        if item.hidden:
            continue
        table.add_row(
            _flag_cell(item, theme),
            _RichText(item.type_label, style=theme.metavar),
            _RichText(item.default_text, style=theme.muted),
            _RichText(item.env_display, style=theme.accent),
            _RichText(item.description_with_choices()),
        )
    return table


def _rich_examples(examples: tuple[Example, ...], theme: HelpTheme) -> Any:
    text = _RichText()
    for index, item in enumerate(examples):
        if index:
            text.append("\n\n")
        text.append("$ ", style=theme.muted)
        text.append(item.command, style=theme.accent)
        if item.description:
            text.append("\n")
            text.append(item.description, style=f"italic {theme.muted}")
    return text


def _rich_related(names: tuple[str, ...], registry: HelpRegistry, theme: HelpTheme, *, kind: str = "command") -> Any:
    text = _RichText()
    for index, name in enumerate(names):
        if index:
            text.append("\n")
        if kind == "command":
            entry = registry.get_command(name)
            label = f"{registry.prog} {entry.name}" if entry is not None else name
            summary = entry.summary if entry is not None else ""
        else:
            entry = registry.get_topic(name)
            label = entry.name if entry is not None else name
            summary = entry.summary if entry is not None else ""
        text.append("• ", style=theme.accent)
        text.append(label, style=theme.command)
        if summary:
            text.append(" — ", style=theme.muted)
            text.append(summary, style=theme.muted)
    return text


def _rich_bullets(items: tuple[str, ...], theme: HelpTheme, *, marker: str = "•", style: Optional[str] = None) -> Any:
    text = _RichText()
    for index, item in enumerate(items):
        if index:
            text.append("\n")
        text.append(f"{marker} ", style=theme.accent)
        text.append(item, style=style or "")
    return text


def _rich_section_content(section: HelpSection, theme: HelpTheme) -> Any:
    renderables: list[Any] = []
    if section.body:
        renderables.append(_RichMarkdown(section.body))
    if section.items:
        renderables.append(_rich_bullets(section.items, theme))
    if not renderables:
        return _RichText("", style=theme.muted)
    if len(renderables) == 1:
        return renderables[0]
    return _RichGroup(*renderables)


def _footer(registry: HelpRegistry, theme: HelpTheme, hint: Optional[str] = None) -> Any:
    prog = registry.prog
    message = hint or (
        f"Run `{prog} help <command|topic>` for details · "
        f"`{prog} help --topics` to browse topics"
    )
    return _RichText(message, style=theme.muted)


def build_command_renderable(
    spec: CommandSpec,
    *,
    registry: Optional[HelpRegistry] = None,
    theme: Optional[HelpTheme] = None,
) -> Any:
    """Build a Rich renderable for one command help entry."""
    reg = registry if registry is not None else get_default_registry()
    th = _theme(theme)
    prog = reg.prog
    parts: list[Any] = []
    extras: list[str] = []
    if spec.aliases:
        extras.append("Aliases: " + ", ".join(f"{prog} {a}" for a in spec.aliases))
    if spec.plugin:
        extras.append(f"Plugin: {spec.plugin}")
    parts.append(
        _header_panel(
            "Command",
            f"{prog} {spec.name}",
            spec.summary,
            th,
            extras=tuple(extras),
            deprecated=spec.deprecated,
        )
    )
    parts.append(
        _panel(
            "Usage",
            _RichText(spec.usage_line(prog), style=th.accent),
            th,
        )
    )
    description = spec.description or spec.summary
    parts.append(_panel("Description", _RichMarkdown(description), th))

    visible_args = tuple(item for item in spec.arguments if not item.hidden)
    if visible_args:
        parts.append(_panel("Arguments", _rich_args_table(visible_args, th), th))

    visible_flags = tuple(item for item in spec.flags if not item.hidden)
    if visible_flags:
        parts.append(_panel("Flags", _rich_flags_table(visible_flags, th), th))

    for section in spec.extra_sections:
        parts.append(_panel(section.title, _rich_section_content(section, th), th))

    if spec.examples:
        parts.append(_panel("Examples", _rich_examples(spec.examples, th), th))

    if spec.related:
        parts.append(
            _panel(
                "Related Commands",
                _rich_related(spec.related, reg, th, kind="command"),
                th,
            )
        )

    if spec.tips:
        parts.append(_panel("Tips", _rich_bullets(spec.tips, th), th))

    if spec.see_also:
        parts.append(
            _panel(
                "See Also",
                _rich_bullets(spec.see_also, th, style=th.muted),
                th,
            )
        )

    parts.append(_footer(reg, th))
    return _RichGroup(*parts)


def build_topic_renderable(
    topic: TopicSpec,
    *,
    registry: Optional[HelpRegistry] = None,
    theme: Optional[HelpTheme] = None,
) -> Any:
    """Build a Rich renderable for one help topic."""
    reg = registry if registry is not None else get_default_registry()
    th = _theme(theme)
    parts: list[Any] = []
    extras = [f"Topic: {topic.name}"]
    if topic.aliases:
        extras.append("Aliases: " + ", ".join(topic.aliases))
    if topic.plugin:
        extras.append(f"Plugin: {topic.plugin}")
    parts.append(
        _header_panel(
            "Topic",
            topic.title,
            topic.summary,
            th,
            extras=tuple(extras),
        )
    )
    if topic.body:
        parts.append(_panel("Overview", _RichMarkdown(topic.body), th))
    for section in topic.sections:
        parts.append(_panel(section.title, _rich_section_content(section, th), th))
    if topic.examples:
        parts.append(_panel("Examples", _rich_examples(topic.examples, th), th))
    if topic.related_commands:
        parts.append(
            _panel(
                "Related Commands",
                _rich_related(topic.related_commands, reg, th, kind="command"),
                th,
            )
        )
    if topic.related_topics:
        parts.append(
            _panel(
                "Related Topics",
                _rich_related(topic.related_topics, reg, th, kind="topic"),
                th,
            )
        )
    if topic.tips:
        parts.append(_panel("Tips", _rich_bullets(topic.tips, th), th))
    if topic.see_also:
        parts.append(
            _panel(
                "See Also",
                _rich_bullets(topic.see_also, th, style=th.muted),
                th,
            )
        )
    parts.append(_footer(reg, th))
    return _RichGroup(*parts)


def _rich_overview_commands_table(commands: tuple[CommandSpec, ...], theme: HelpTheme) -> Any:
    table = _RichTable(
        box=_box.SIMPLE,
        show_header=False,
        expand=True,
        padding=(0, 1),
    )
    table.add_column("Command", style=theme.command, overflow="fold")
    table.add_column("Summary", overflow="fold", ratio=2)
    for spec in commands:
        table.add_row(_RichText(spec.name, style=theme.command), _RichText(spec.summary))
    return table


def build_overview_renderable(
    registry: Optional[HelpRegistry] = None,
    *,
    theme: Optional[HelpTheme] = None,
) -> Any:
    """Build the Rich renderable for the no-argument overview."""
    reg = registry if registry is not None else get_default_registry()
    th = _theme(theme)
    overview = build_overview(reg)
    parts: list[Any] = []

    header = _RichText()
    header.append(reg.prog, style=th.title)
    if overview.version:
        header.append(f"  v{overview.version}", style=th.muted)
    if overview.tagline:
        header.append("\n\n")
        header.append(overview.tagline, style=th.summary)
    header.append("\n")
    header.append(overview.summary)
    parts.append(_panel("QWAN Command Line Help", header, th, border_style=th.accent))

    usage_text = _RichText()
    for index, line in enumerate(overview.usage_lines):
        if index:
            usage_text.append("\n")
        usage_text.append(line, style=th.accent)
    parts.append(_panel("Usage", usage_text, th))

    for group in overview.groups:
        parts.append(
            _panel(
                f"{group.name}",
                _rich_overview_commands_table(group.commands, th),
                th,
            )
        )

    if overview.topics:
        topic_table = _RichTable(
            box=_box.SIMPLE,
            show_header=False,
            expand=True,
            padding=(0, 1),
        )
        topic_table.add_column("Topic", style=th.accent, overflow="fold")
        topic_table.add_column("Summary", overflow="fold", ratio=2)
        for topic in overview.topics:
            topic_table.add_row(
                _RichText(topic.name, style=th.accent),
                _RichText(topic.summary),
            )
        parts.append(_panel("Topics", topic_table, th))

    if overview.global_flags:
        parts.append(
            _panel(
                "Global Options",
                _rich_flags_table(overview.global_flags, th),
                th,
            )
        )

    if overview.quick_start:
        parts.append(
            _panel("Quick Start", _rich_examples(overview.quick_start, th), th)
        )

    if overview.tips:
        parts.append(_panel("Tips", _rich_bullets(overview.tips, th), th))

    if overview.footer_hint:
        parts.append(_RichText(overview.footer_hint, style=th.muted))
    return _RichGroup(*parts)


def _not_found_message(query: str, registry: HelpRegistry) -> tuple[str, list[Any]]:
    suggestions = registry.suggestions(query, limit=3)
    message = f"No command or topic named {query!r} is registered."
    details: list[Any] = []
    if suggestions:
        details.append(("Did you mean:", "heading"))
        for item in suggestions:
            details.append((f"  {item.label}", "suggestion"))
    details.append(
        (
            f"Run `{registry.prog} help` for the overview or "
            f"`{registry.prog} help --topics` to browse topics.",
            "muted",
        )
    )
    return message, details


def build_not_found_renderable(
    query: str,
    *,
    registry: Optional[HelpRegistry] = None,
    theme: Optional[HelpTheme] = None,
) -> Any:
    """Build a Rich did-you-mean panel for an unknown command/topic."""
    reg = registry if registry is not None else get_default_registry()
    th = _theme(theme)
    message, details = _not_found_message(query, reg)
    text = _RichText()
    text.append(message, style=th.error)
    for line, role in details:
        text.append("\n")
        if role == "heading":
            text.append(line, style=th.heading)
        elif role == "suggestion":
            text.append(line, style=th.suggestion)
        else:
            text.append(line, style=th.muted)
    return _panel("Unknown Help Target", text, th, border_style=th.error)


def build_renderable(
    target: Optional[Union[str, CommandSpec, TopicSpec, Overview]] = None,
    *,
    registry: Optional[HelpRegistry] = None,
    theme: Optional[HelpTheme] = None,
) -> Any:
    """Build a Rich renderable for an overview, command, topic or string."""
    reg = registry if registry is not None else get_default_registry()
    if target is None or (isinstance(target, str) and not target.strip()):
        return build_overview_renderable(reg, theme=theme)
    if isinstance(target, Overview):
        return build_overview_renderable(reg, theme=theme)
    if isinstance(target, CommandSpec):
        return build_command_renderable(target, registry=reg, theme=theme)
    if isinstance(target, TopicSpec):
        return build_topic_renderable(target, registry=reg, theme=theme)
    entry = reg.resolve(str(target))
    if entry is None:
        return build_not_found_renderable(str(target).strip(), registry=reg, theme=theme)
    if isinstance(entry, CommandSpec):
        return build_command_renderable(entry, registry=reg, theme=theme)
    return build_topic_renderable(entry, registry=reg, theme=theme)


# ---------------------------------------------------------------------------
# Plain ASCII fallback renderer (width-aware, no ANSI)
# ---------------------------------------------------------------------------
def _plain_box(title: str, content_lines: list[str], width: int) -> list[str]:
    width = max(12, int(width))
    inner = max(8, width - 4)
    wrapped: list[str] = []
    for line in content_lines:
        if line == "":
            wrapped.append("")
            continue
        if visible_width(line) <= inner:
            wrapped.append(line)
        else:
            wrapped.extend(wrap_paragraphs(line, inner))
    title_text = truncate_text(title, max(1, width - 8))
    prefix = f"+-- {title_text} "
    fill = max(1, width - visible_width(prefix) - 1)
    top = f"{prefix}{'-' * fill}+"
    bottom = "+" + "-" * (width - 2) + "+"
    lines = [top]
    for line in wrapped:
        pad = max(0, inner - visible_width(line))
        lines.append(f"| {line}{' ' * pad} |")
    lines.append(bottom)
    return lines


def _plain_wrap(text: str, width: int, indent: str = "") -> list[str]:
    body_width = max(8, width - visible_width(indent))
    return [
        f"{indent}{line}" if line else ""
        for line in wrap_paragraphs(text, body_width)
    ]


def _plain_args(arguments: tuple[PositionalSpec, ...], width: int) -> list[str]:
    lines: list[str] = []
    for item in arguments:
        if item.hidden:
            continue
        lines.append(f"{item.syntax}  ({item.type_label}, {'required' if item.required else 'optional'})")
        meta = f"default: {item.default_text}"
        if item.choices:
            meta += f"; choices: {item.choices_text}"
        lines.extend(_plain_wrap(meta, max(8, width - 4), "  "))
        if item.description_with_choices():
            lines.extend(_plain_wrap(item.description_with_choices(), max(8, width - 4), "  "))
        lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def _plain_flags(flags: tuple[FlagSpec, ...], width: int) -> list[str]:
    lines: list[str] = []
    for item in flags:
        if item.hidden:
            continue
        lines.append(item.display_name)
        meta = f"type: {item.type_label}; default: {item.default_text}; env: {item.env_display}"
        if item.choices:
            meta += f"; choices: {item.choices_text}"
        if item.required:
            meta += "; required"
        if item.repeatable:
            meta += "; repeatable"
        lines.extend(_plain_wrap(meta, max(8, width - 4), "  "))
        if item.description_with_choices():
            lines.extend(_plain_wrap(item.description_with_choices(), max(8, width - 4), "  "))
        lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def _plain_examples(examples: tuple[Example, ...], width: int) -> list[str]:
    lines: list[str] = []
    for item in examples:
        lines.extend(_plain_wrap(f"$ {item.command}", width))
        if item.description:
            lines.extend(_plain_wrap(item.description, max(8, width - 2), "  "))
        lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def _plain_bullets(items: tuple[str, ...], width: int) -> list[str]:
    lines: list[str] = []
    for item in items:
        lines.extend(_plain_wrap(f"- {item}", width))
    return lines


def _plain_section(section: HelpSection, width: int) -> list[str]:
    lines: list[str] = []
    if section.body:
        lines.extend(_plain_wrap(section.body, width))
    if section.items:
        if lines:
            lines.append("")
        lines.extend(_plain_bullets(section.items, width))
    return lines


def _plain_related(names: tuple[str, ...], registry: HelpRegistry, *, kind: str = "command") -> list[str]:
    lines: list[str] = []
    for name in names:
        if kind == "command":
            entry = registry.get_command(name)
            label = f"{registry.prog} {entry.name}" if entry is not None else name
            summary = entry.summary if entry is not None else ""
        else:
            entry = registry.get_topic(name)
            label = entry.name if entry is not None else name
            summary = entry.summary if entry is not None else ""
        lines.append(f"- {label}" + (f" — {summary}" if summary else ""))
    return lines


def _plain_command(spec: CommandSpec, reg: HelpRegistry, width: int) -> str:
    prog = reg.prog
    lines: list[str] = []
    header = [spec.summary]
    if spec.aliases:
        header.append("Aliases: " + ", ".join(f"{prog} {alias}" for alias in spec.aliases))
    if spec.plugin:
        header.append(f"Plugin: {spec.plugin}")
    if spec.deprecated:
        header.append(f"Deprecated: {spec.deprecated}")
    lines.extend(_plain_box(f"{prog} {spec.name}", header, width))
    lines.append("")
    lines.extend(_plain_box("Usage", [spec.usage_line(prog)], width))
    lines.append("")
    description = spec.description or spec.summary
    lines.extend(_plain_box("Description", _plain_wrap(description, max(8, width - 4)), width))
    lines.append("")
    visible_args = tuple(item for item in spec.arguments if not item.hidden)
    if visible_args:
        lines.extend(_plain_box("Arguments", _plain_args(visible_args, width - 4), width))
        lines.append("")
    visible_flags = tuple(item for item in spec.flags if not item.hidden)
    if visible_flags:
        lines.extend(_plain_box("Flags", _plain_flags(visible_flags, width - 4), width))
        lines.append("")
    for section in spec.extra_sections:
        lines.extend(_plain_box(section.title, _plain_section(section, width - 4), width))
        lines.append("")
    if spec.examples:
        lines.extend(_plain_box("Examples", _plain_examples(spec.examples, width - 4), width))
        lines.append("")
    if spec.related:
        lines.extend(
            _plain_box(
                "Related Commands",
                _plain_related(spec.related, reg, kind="command"),
                width,
            )
        )
        lines.append("")
    if spec.tips:
        lines.extend(_plain_box("Tips", _plain_wrap("\n".join(spec.tips), width - 4), width))
        lines.append("")
    if spec.see_also:
        lines.extend(_plain_box("See Also", _plain_bullets(spec.see_also, width - 4), width))
        lines.append("")
    lines.append(f"Run `{prog} help` for the overview.")
    return "\n".join(lines).rstrip() + "\n"


def _plain_topic(topic: TopicSpec, reg: HelpRegistry, width: int) -> str:
    prog = reg.prog
    lines: list[str] = []
    header = [f"Topic: {topic.name}", topic.summary]
    if topic.aliases:
        header.append("Aliases: " + ", ".join(topic.aliases))
    if topic.plugin:
        header.append(f"Plugin: {topic.plugin}")
    lines.extend(_plain_box(topic.title, header, width))
    lines.append("")
    if topic.body:
        lines.extend(_plain_box("Overview", _plain_wrap(topic.body, width - 4), width))
        lines.append("")
    for section in topic.sections:
        lines.extend(_plain_box(section.title, _plain_section(section, width - 4), width))
        lines.append("")
    if topic.examples:
        lines.extend(_plain_box("Examples", _plain_examples(topic.examples, width - 4), width))
        lines.append("")
    if topic.related_commands:
        lines.extend(
            _plain_box(
                "Related Commands",
                _plain_related(topic.related_commands, reg, kind="command"),
                width,
            )
        )
        lines.append("")
    if topic.related_topics:
        lines.extend(
            _plain_box(
                "Related Topics",
                _plain_related(topic.related_topics, reg, kind="topic"),
                width,
            )
        )
        lines.append("")
    if topic.tips:
        lines.extend(_plain_box("Tips", _plain_bullets(topic.tips, width - 4), width))
        lines.append("")
    if topic.see_also:
        lines.extend(_plain_box("See Also", _plain_bullets(topic.see_also, width - 4), width))
        lines.append("")
    lines.append(f"Run `{prog} help` for the overview.")
    return "\n".join(lines).rstrip() + "\n"


def _plain_overview(reg: HelpRegistry, width: int) -> str:
    overview = build_overview(reg)
    inner = width - 4
    lines: list[str] = []
    header = []
    title = reg.prog + (f" v{overview.version}" if overview.version else "")
    header.append(title)
    if overview.tagline:
        header.append(overview.tagline)
    header.append(overview.summary)
    lines.extend(_plain_box("QWAN Command Line Help", _plain_wrap("\n".join(header), inner), width))
    lines.append("")
    lines.extend(_plain_box("Usage", list(overview.usage_lines), width))
    lines.append("")
    for group in overview.groups:
        group_lines: list[str] = []
        for spec in group.commands:
            group_lines.extend(_plain_wrap(f"{spec.name} — {spec.summary}", inner))
        lines.extend(_plain_box(group.name, group_lines, width))
        lines.append("")
    if overview.topics:
        topic_lines: list[str] = []
        for topic in overview.topics:
            topic_lines.extend(_plain_wrap(f"{topic.name} — {topic.summary}", inner))
        lines.extend(_plain_box("Topics", topic_lines, width))
        lines.append("")
    if overview.global_flags:
        lines.extend(_plain_box("Global Options", _plain_flags(overview.global_flags, inner), width))
        lines.append("")
    if overview.quick_start:
        lines.extend(_plain_box("Quick Start", _plain_examples(overview.quick_start, inner), width))
        lines.append("")
    if overview.tips:
        lines.extend(_plain_box("Tips", _plain_bullets(overview.tips, inner), width))
        lines.append("")
    if overview.footer_hint:
        lines.extend(_plain_wrap(overview.footer_hint, width))
    return "\n".join(lines).rstrip() + "\n"


def _plain_not_found(query: str, reg: HelpRegistry, width: int) -> str:
    message, details = _not_found_message(query, reg)
    lines = [message]
    for text, role in details:
        if role == "heading":
            lines.append(text)
        elif role == "suggestion":
            lines.append(text)
        else:
            lines.append(text)
    return "\n".join(_plain_box("Unknown Help Target", _plain_wrap("\n".join(lines), width - 4), width)) + "\n"


def plain_help_text(
    target: Optional[Union[str, CommandSpec, TopicSpec, Overview]] = None,
    *,
    registry: Optional[HelpRegistry] = None,
    width: Optional[int] = None,
) -> str:
    """Render help with the width-aware plain ASCII renderer."""
    reg = registry if registry is not None else get_default_registry()
    effective_width = (
        normalize_width(width) if width is not None else terminal_width()
    )
    lines: list[str]
    if target is None or (isinstance(target, str) and not target.strip()):
        lines = [_plain_overview(reg, effective_width)]
    elif isinstance(target, Overview):
        lines = [_plain_overview(reg, effective_width)]
    elif isinstance(target, CommandSpec):
        lines = [_plain_command(target, reg, effective_width)]
    elif isinstance(target, TopicSpec):
        lines = [_plain_topic(target, reg, effective_width)]
    else:
        entry = reg.resolve(str(target))
        if entry is None:
            lines = [_plain_not_found(str(target).strip(), reg, effective_width)]
        elif isinstance(entry, CommandSpec):
            lines = [_plain_command(entry, reg, effective_width)]
        else:
            lines = [_plain_topic(entry, reg, effective_width)]
    return strip_ansi("".join(lines))


# ---------------------------------------------------------------------------
# Public rendering API
# ---------------------------------------------------------------------------
def render_to_string(
    target: Optional[Union[str, CommandSpec, TopicSpec, Overview]] = None,
    *,
    registry: Optional[HelpRegistry] = None,
    width: Optional[int] = None,
    color: bool = True,
    theme: Optional[HelpTheme] = None,
) -> str:
    """Render help to a string using Rich when available (ANSI optional)."""
    reg = registry if registry is not None else get_default_registry()
    effective_width = (
        normalize_width(width) if width is not None else terminal_width()
    )
    if not RICH_AVAILABLE:
        return plain_help_text(target, registry=reg, width=effective_width)
    renderable = build_renderable(target, registry=reg, theme=theme)
    buffer = io.StringIO()
    if color:
        console = _RichConsole(
            file=buffer,
            width=effective_width,
            force_terminal=True,
            color_system="truecolor",
            highlight=False,
            legacy_windows=False,
            soft_wrap=False,
        )
        console.print(renderable)
        return buffer.getvalue()
    console = _RichConsole(
        file=buffer,
        width=effective_width,
        force_terminal=False,
        color_system=None,
        no_color=True,
        highlight=False,
        legacy_windows=False,
        soft_wrap=False,
    )
    console.print(renderable)
    return strip_ansi(buffer.getvalue())


def render_help(
    target: Optional[Union[str, CommandSpec, TopicSpec, Overview]] = None,
    *,
    registry: Optional[HelpRegistry] = None,
    width: Optional[int] = None,
    color: bool = True,
    theme: Optional[HelpTheme] = None,
) -> str:
    """Alias for :func:`render_to_string`."""
    return render_to_string(
        target,
        registry=registry,
        width=width,
        color=color,
        theme=theme,
    )


def print_help(
    target: Optional[Union[str, CommandSpec, TopicSpec, Overview]] = None,
    *,
    registry: Optional[HelpRegistry] = None,
    console: Any = None,
    width: Optional[int] = None,
    theme: Optional[HelpTheme] = None,
    plain: bool = False,
) -> None:
    """Print help to a Rich console (or plain stdout when unavailable/forced)."""
    reg = registry if registry is not None else get_default_registry()
    if plain or not RICH_AVAILABLE:
        effective_width = (
            normalize_width(width) if width is not None else terminal_width()
        )
        print(plain_help_text(target, registry=reg, width=effective_width), end="")
        return
    if console is None:
        console_kwargs: dict[str, Any] = {"highlight": False}
        if width is not None:
            console_kwargs["width"] = normalize_width(width)
        console = _RichConsole(**console_kwargs)
    console.print(build_renderable(target, registry=reg, theme=theme))
