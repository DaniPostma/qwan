"""Markdown export for QWAN shell help.

Converts command specs, topic specs and the overview into clean GitHub-flavored
Markdown.  Prose is wrapped when an explicit ``width`` is supplied; tables and
code examples remain structural.  No third-party dependency is required.
"""

from __future__ import annotations

from typing import Optional, Union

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
from .text import parse_blocks, wrap_paragraphs

__all__ = [
    "command_to_markdown",
    "topic_to_markdown",
    "overview_to_markdown",
    "export_markdown",
    "export_all_markdown",
    "flags_table_markdown",
    "arguments_table_markdown",
]


def _heading(level: int, text: str) -> str:
    return f"{'#' * max(1, min(6, level))} {text}"


def _code_span(text: str) -> str:
    raw = str(text)
    if "`" not in raw:
        return f"`{raw}`"
    return f"``{raw}``"


def _cell(text: str) -> str:
    value = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    value = value.replace("|", "\\|")
    value = value.replace("\n", "<br>")
    return value.strip() or "—"


def _prose(text: str, width: Optional[int], level: int = 0) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    if width is None:
        return raw
    indent = "  " * max(0, level)
    return "\n".join(wrap_paragraphs(raw, int(width), indent=indent))


def _section_prose(section: HelpSection, width: Optional[int], level: int) -> list[str]:
    lines: list[str] = []
    if section.body:
        lines.append(_prose(section.body, width, level))
        lines.append("")
    for item in section.items:
        lines.append(f"- {item}")
    if section.items:
        lines.append("")
    return lines


def flags_table_markdown(flags: tuple[FlagSpec, ...]) -> str:
    """Render the flags table with type/default/environment columns."""
    visible = [item for item in flags if not item.hidden]
    if not visible:
        return ""
    lines = [
        "| Flag | Type | Default | Env | Description |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in visible:
        names = item.display_name
        desc = item.description_with_choices()
        lines.append(
            "| {flag} | {typ} | {default} | {env} | {desc} |".format(
                flag=_cell(_code_span(names)),
                typ=_cell(item.type_label),
                default=_cell(item.default_text),
                env=_cell(item.env_display),
                desc=_cell(desc),
            )
        )
    return "\n".join(lines)


def arguments_table_markdown(arguments: tuple[PositionalSpec, ...]) -> str:
    """Render the positional arguments table."""
    visible = [item for item in arguments if not item.hidden]
    if not visible:
        return ""
    lines = [
        "| Argument | Type | Required | Default | Description |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in visible:
        lines.append(
            "| {arg} | {typ} | {required} | {default} | {desc} |".format(
                arg=_cell(_code_span(item.syntax)),
                typ=_cell(item.type_label),
                required=_cell(item.required_label),
                default=_cell(item.default_text),
                desc=_cell(item.description_with_choices()),
            )
        )
    return "\n".join(lines)


def _examples_markdown(examples: tuple[Example, ...]) -> list[str]:
    lines: list[str] = []
    for item in examples:
        lines.append("```sh")
        lines.append(item.shell_line)
        lines.append("```")
        if item.description:
            lines.append("")
            lines.append(item.description)
        lines.append("")
    return lines


def _related_command_lines(names, registry: HelpRegistry) -> list[str]:
    lines: list[str] = []
    prog = registry.prog
    for name in names:
        spec = registry.get_command(name)
        if spec is not None:
            lines.append(f"- {_code_span(f'{prog} {spec.name}')} — {spec.summary}")
        else:
            lines.append(f"- {_code_span(name)}")
    return lines


def command_to_markdown(
    spec: CommandSpec,
    *,
    registry: Optional[HelpRegistry] = None,
    level: int = 1,
    width: Optional[int] = None,
    include_title: bool = True,
) -> str:
    """Render a command help entry as Markdown."""
    reg = registry if registry is not None else get_default_registry()
    prog = reg.prog
    h = level
    lines: list[str] = []
    if include_title:
        lines.append(_heading(h, f"{prog} {spec.name}"))
        lines.append("")
    if spec.deprecated:
        lines.append(f"> **Deprecated:** {spec.deprecated}")
        lines.append("")
    if spec.summary:
        lines.append(f"> {spec.summary}")
        lines.append("")
    if spec.aliases:
        alias_text = ", ".join(_code_span(f"{prog} {alias}") for alias in spec.aliases)
        lines.append(f"**Aliases:** {alias_text}")
        lines.append("")
    if spec.plugin:
        lines.append(f"**Plugin:** {_code_span(spec.plugin)}")
        lines.append("")

    description = spec.description or spec.summary
    lines.append(_heading(h + 1, "Description"))
    lines.append("")
    lines.append(_prose(description, width, h + 1))
    lines.append("")

    lines.append(_heading(h + 1, "Usage"))
    lines.append("")
    lines.append("```text")
    lines.append(spec.usage_line(prog))
    lines.append("```")
    lines.append("")

    args_table = arguments_table_markdown(spec.arguments)
    if args_table:
        lines.append(_heading(h + 1, "Arguments"))
        lines.append("")
        lines.append(args_table)
        lines.append("")

    flags_table = flags_table_markdown(spec.flags)
    if flags_table:
        lines.append(_heading(h + 1, "Flags"))
        lines.append("")
        lines.append(flags_table)
        lines.append("")
        if spec.flags and any(item.hidden for item in spec.flags):
            lines.append("_Hidden flags are omitted from this table._")
            lines.append("")

    for section in spec.extra_sections:
        lines.append(_heading(h + 1, section.title))
        lines.append("")
        lines.extend(_section_prose(section, width, h + 1))

    if spec.examples:
        lines.append(_heading(h + 1, "Examples"))
        lines.append("")
        lines.extend(_examples_markdown(spec.examples))

    if spec.related:
        lines.append(_heading(h + 1, "Related Commands"))
        lines.append("")
        lines.extend(_related_command_lines(spec.related, reg))
        lines.append("")

    if spec.tips:
        lines.append(_heading(h + 1, "Tips"))
        lines.append("")
        for tip in spec.tips:
            lines.append(f"- {tip}")
        lines.append("")

    if spec.see_also:
        lines.append(_heading(h + 1, "See Also"))
        lines.append("")
        for item in spec.see_also:
            lines.append(f"- {item}")
        lines.append("")

    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"


def topic_to_markdown(
    topic: TopicSpec,
    *,
    registry: Optional[HelpRegistry] = None,
    level: int = 1,
    width: Optional[int] = None,
    include_title: bool = True,
) -> str:
    """Render a topic help entry as Markdown."""
    reg = registry if registry is not None else get_default_registry()
    prog = reg.prog
    h = level
    lines: list[str] = []
    if include_title:
        lines.append(_heading(h, topic.title))
        lines.append("")
    lines.append(f"> {topic.summary}")
    lines.append("")
    lines.append(f"**Topic:** {_code_span(topic.name)}")
    if topic.aliases:
        aliases = ", ".join(_code_span(alias) for alias in topic.aliases)
        lines.append(f"**Aliases:** {aliases}")
    if topic.plugin:
        lines.append(f"**Plugin:** {_code_span(topic.plugin)}")
    lines.append("")

    if topic.body:
        for block in parse_blocks(topic.body):
            if block.kind == "heading":
                lines.append(_heading(h + max(1, block.level), block.text))
                lines.append("")
            elif block.kind == "paragraph":
                lines.append(_prose(block.text, width, h))
                lines.append("")
            elif block.kind == "bullets":
                for item in block.items:
                    lines.append(f"- {item}")
                lines.append("")
            elif block.kind == "code":
                lines.append("```" + block.language)
                lines.append(block.text)
                lines.append("```")
                lines.append("")

    for section in topic.sections:
        lines.append(_heading(h + 1, section.title))
        lines.append("")
        lines.extend(_section_prose(section, width, h + 1))

    if topic.examples:
        lines.append(_heading(h + 1, "Examples"))
        lines.append("")
        lines.extend(_examples_markdown(topic.examples))

    if topic.related_commands:
        lines.append(_heading(h + 1, "Related Commands"))
        lines.append("")
        lines.extend(_related_command_lines(topic.related_commands, reg))
        lines.append("")

    if topic.related_topics:
        lines.append(_heading(h + 1, "Related Topics"))
        lines.append("")
        for name in topic.related_topics:
            related = reg.get_topic(name)
            if related is not None:
                lines.append(f"- {_code_span(related.name)} — {related.summary}")
            else:
                lines.append(f"- {_code_span(name)}")
        lines.append("")

    if topic.tips:
        lines.append(_heading(h + 1, "Tips"))
        lines.append("")
        for tip in topic.tips:
            lines.append(f"- {tip}")
        lines.append("")

    if topic.see_also:
        lines.append(_heading(h + 1, "See Also"))
        lines.append("")
        for item in topic.see_also:
            lines.append(f"- {item}")
        lines.append("")

    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"


def overview_to_markdown(
    registry: Optional[HelpRegistry] = None,
    *,
    level: int = 1,
    width: Optional[int] = None,
) -> str:
    """Render the no-argument overview as Markdown."""
    reg = registry if registry is not None else get_default_registry()
    overview = build_overview(reg)
    h = level
    lines: list[str] = []
    title = "QWAN CLI"
    if overview.version:
        title = f"{title} {overview.version}"
    lines.append(_heading(h, title))
    lines.append("")
    if overview.tagline:
        lines.append(f"*{overview.tagline}*")
        lines.append("")
    lines.append(_prose(overview.summary, width, h))
    lines.append("")

    lines.append(_heading(h + 1, "Usage"))
    lines.append("")
    lines.append("```text")
    lines.extend(overview.usage_lines)
    lines.append("```")
    lines.append("")

    lines.append(_heading(h + 1, "Commands"))
    lines.append("")
    for group in overview.groups:
        lines.append(_heading(h + 2, group.name))
        lines.append("")
        lines.append("| Command | Summary |")
        lines.append("| --- | --- |")
        for spec in group.commands:
            command = f"{reg.prog} {spec.name}"
            lines.append(
                f"| {_cell(_code_span(command))} | {_cell(spec.summary)} |"
            )
        lines.append("")

    if overview.topics:
        lines.append(_heading(h + 1, "Topics"))
        lines.append("")
        lines.append("| Topic | Summary |")
        lines.append("| --- | --- |")
        for topic in overview.topics:
            lines.append(
                f"| {_cell(_code_span(topic.name))} | {_cell(topic.summary)} |"
            )
        lines.append("")

    if overview.global_flags:
        lines.append(_heading(h + 1, "Global Options"))
        lines.append("")
        lines.append(flags_table_markdown(overview.global_flags))
        lines.append("")

    lines.append(_heading(h + 1, "Quick Start"))
    lines.append("")
    lines.extend(_examples_markdown(overview.quick_start))

    if overview.tips:
        lines.append(_heading(h + 1, "Tips"))
        lines.append("")
        for tip in overview.tips:
            lines.append(f"- {tip}")
        lines.append("")

    if overview.footer_hint:
        lines.append(f"_{overview.footer_hint}_")
        lines.append("")

    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"


def export_markdown(
    target: Optional[Union[str, CommandSpec, TopicSpec]] = None,
    *,
    registry: Optional[HelpRegistry] = None,
    width: Optional[int] = None,
) -> str:
    """Export a command, topic, or the overview as Markdown."""
    reg = registry if registry is not None else get_default_registry()
    if target is None or (isinstance(target, str) and not target.strip()):
        return overview_to_markdown(reg, width=width)
    entry: Optional[Union[CommandSpec, TopicSpec]]
    if isinstance(target, (CommandSpec, TopicSpec)):
        entry = target
    else:
        entry = reg.resolve(str(target))
    if entry is None:
        query = str(target).strip()
        matches = reg.suggest(query, limit=3)
        lines = [f"# Unknown help target: {query}", ""]
        lines.append(f"No command or topic named `{query}` is registered.")
        if matches:
            lines.append("")
            lines.append("Did you mean: " + ", ".join(f"`{item}`" for item in matches) + "?")
        return "\n".join(lines) + "\n"
    if isinstance(entry, CommandSpec):
        return command_to_markdown(entry, registry=reg, width=width)
    return topic_to_markdown(entry, registry=reg, width=width)


def export_all_markdown(
    registry: Optional[HelpRegistry] = None,
    *,
    width: Optional[int] = None,
    include_overview: bool = True,
    include_commands: bool = True,
    include_topics: bool = True,
) -> str:
    """Export a complete single-file Markdown manual for all help entries."""
    reg = registry if registry is not None else get_default_registry()
    parts: list[str] = []
    if include_overview:
        parts.append(overview_to_markdown(reg, width=width))
    if include_commands:
        for spec in reg.commands():
            parts.append(command_to_markdown(spec, registry=reg, width=width))
    if include_topics:
        for topic in reg.topics():
            parts.append(topic_to_markdown(topic, registry=reg, width=width))
    return "\n---\n\n".join(part.rstrip("\n") for part in parts) + "\n"
