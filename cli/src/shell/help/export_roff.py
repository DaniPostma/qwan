"""roff / man-page export for QWAN shell help.

Generates portable man(7)-style pages for commands (section 1), the overview
(``qwan.1``), and topics (section 7).  Output is plain ASCII/UTF-8 roff using
standard macros (``.TH``, ``.SH``, ``.SS``, ``.TP``, ``.PP``, ``.IP``,
``.RS``/``.RE``, ``.nf``/``.fi``) and requires no mandoc-specific extensions.
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any, Iterable, Optional, Union

from .model import (
    CommandSpec,
    Example,
    FlagSpec,
    HelpSection,
    PositionalSpec,
    TopicSpec,
)
from .registry import HelpRegistry, get_default_registry
from .text import parse_blocks, slugify

__all__ = [
    "escape_roff",
    "command_to_man",
    "topic_to_man",
    "overview_to_man",
    "export_roff",
    "export_man",
    "export_man_pages",
    "man_page_name",
]

_INLINE_RE = re.compile(r"`([^`]+)`|\*\*(.+?)\*\*")

_UNICODE_TRANSLATIONS = {
    "\u2014": "\\(em",
    "\u2013": "\\(en",
    "\u2026": "\\(...",
    "\u2018": "\\(oq",
    "\u2019": "\\(cq",
    "\u201c": "\\(lq",
    "\u201d": "\\(rq",
    "\u00a0": "\\ ",
    "\u2022": "\\(bu",
    "\u00b7": "\\(pc",
}


def escape_roff(text: Any) -> str:
    """Escape arbitrary text for roff body content.

    Backslashes become ``\\e``, hyphens become ``\\-`` (so flags display
    literally), common typographic punctuation becomes portable roff escapes,
    and lines starting with ``.`` or ``'`` are guarded with ``\\&``.
    """
    raw = str(text if text is not None else "")
    raw = raw.replace("\\", "\\e")
    raw = raw.replace("-", "\\-")
    for char, replacement in _UNICODE_TRANSLATIONS.items():
        raw = raw.replace(char, replacement)
    out_lines: list[str] = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.startswith(".") or line.startswith("'"):
            line = "\\&" + line
        out_lines.append(line)
    return "\n".join(out_lines)


def _arg(text: Any) -> str:
    """Escape a quoted macro argument (for example ``.TH``)."""
    raw = str(text if text is not None else "")
    raw = raw.replace("\\", "\\e").replace('"', "\\(dq")
    raw = raw.replace("\n", " ")
    return raw


def _inline(text: Any) -> str:
    """Render inline backtick code and ``**bold**`` as roff font macros."""
    raw = str(text if text is not None else "")
    parts: list[str] = []
    pos = 0
    for match in _INLINE_RE.finditer(raw):
        parts.append(escape_roff(raw[pos : match.start()]))
        if match.group(1) is not None:
            code = escape_roff(match.group(1))
            parts.append(f"\\f(CW{code}\\fR")
        else:
            strong = escape_roff(match.group(2))
            parts.append(f"\\fB{strong}\\fR")
        pos = match.end()
    parts.append(escape_roff(raw[pos:]))
    return "".join(parts)


def _date_string(date: Optional[str]) -> str:
    if date:
        return str(date)
    return _dt.date.today().isoformat()


def _th_header(
    title: str,
    section: str,
    date: Optional[str],
    footer: str,
    manual: str = "QWAN Manual",
) -> str:
    header_title = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(title)).strip("-").upper() or "QWAN"
    return (
        f'.TH "{_arg(header_title)}" "{_arg(section)}" '
        f'"{_arg(_date_string(date))}" "{_arg(footer)}" "{_arg(manual)}"'
    )


def _paragraphs(text: str) -> list[str]:
    raw = str(text or "").strip()
    if not raw:
        return []
    blocks = [block.strip() for block in re.split(r"\n\s*\n", raw) if block.strip()]
    lines: list[str] = []
    for block in blocks:
        lines.append(".PP")
        lines.append(_inline(block.replace("\n", " ")))
    return lines


def _bullet_list(items: Iterable[str]) -> list[str]:
    lines: list[str] = []
    for item in items:
        lines.append(".IP \\(bu 2")
        lines.append(_inline(item))
    return lines


def _flag_tag(item: FlagSpec) -> str:
    names = ", ".join(
        f"\\fB{escape_roff(name)}\\fR" for name in item.names
    )
    if item.takes_value:
        names += f" \\fI{escape_roff(item.metavar)}\\fR"
    return names


def _flag_meta(item: FlagSpec) -> str:
    details: list[str] = []
    details.append(f"\\fIType:\\fR {escape_roff(item.type_label)}")
    details.append(f"\\fIDefault:\\fR {_inline(item.default_text)}")
    if item.env:
        details.append(f"\\fIEnv:\\fR \\f(CW{escape_roff(item.env)}\\fR")
    if item.choices:
        details.append(
            "\\fIChoices:\\fR "
            + ", ".join(escape_roff(choice) for choice in item.choices)
        )
    if item.required:
        details.append("\\fIRequired.\\fR")
    if item.repeatable:
        details.append("\\fIRepeatable.\\fR")
    if item.deprecated:
        details.append(f"\\fIDeprecated:\\fR {_inline(item.deprecated)}")
    return "; ".join(details)


def _flags_roff(flags: Iterable[FlagSpec]) -> list[str]:
    lines: list[str] = []
    for item in flags:
        if item.hidden:
            continue
        lines.append(".TP")
        lines.append(_flag_tag(item))
        lines.append(_inline(item.description_with_choices()))
        lines.append(".RS")
        lines.append(_flag_meta(item))
        lines.append(".RE")
    return lines


def _arguments_roff(arguments: Iterable[PositionalSpec]) -> list[str]:
    lines: list[str] = []
    for item in arguments:
        if item.hidden:
            continue
        lines.append(".TP")
        lines.append(f"\\fB{escape_roff(item.syntax)}\\fR")
        lines.append(_inline(item.description_with_choices()))
        meta = (
            f"\\fIType:\\fR {escape_roff(item.type_label)}; "
            f"\\fIDefault:\\fR {_inline(item.default_text)}; "
            + ("\\fIRequired.\\fR" if item.required else "\\fIOptional.\\fR")
        )
        if item.choices:
            meta += (
                "; \\fIChoices:\\fR "
                + ", ".join(escape_roff(choice) for choice in item.choices)
            )
        lines.append(".RS")
        lines.append(meta)
        lines.append(".RE")
    return lines


def _examples_roff(examples: Iterable[Example]) -> list[str]:
    lines: list[str] = []
    for item in examples:
        lines.append(".PP")
        lines.append(".RS")
        lines.append(".nf")
        lines.append(f"\\f(CW{escape_roff(item.shell_line)}\\fR")
        lines.append(".fi")
        lines.append(".RE")
        if item.description:
            lines.append(_inline(item.description))
    return lines


def _section_blocks_roff(section: HelpSection, heading: str = ".SH") -> list[str]:
    title = escape_roff(section.title.upper())
    lines: list[str] = [f'{heading} "{title}"' if " " in title else f"{heading} {title}"]
    if section.body:
        for block in parse_blocks(section.body):
            if block.kind == "heading":
                sub = escape_roff(block.text)
                lines.append(f'.SS "{sub}"')
            elif block.kind == "paragraph":
                lines.append(".PP")
                lines.append(_inline(block.text))
            elif block.kind == "bullets":
                lines.extend(_bullet_list(block.items))
            elif block.kind == "code":
                lines.append(".PP")
                lines.append(".RS")
                lines.append(".nf")
                for code_line in block.text.split("\n"):
                    lines.append(f"\\f(CW{escape_roff(code_line)}\\fR")
                lines.append(".fi")
                lines.append(".RE")
    if section.items:
        lines.extend(_bullet_list(section.items))
    return lines


def _body_blocks_roff(text: str) -> list[str]:
    lines: list[str] = []
    for block in parse_blocks(text):
        if block.kind == "heading":
            title = escape_roff(block.text)
            lines.append(f'.SS "{title}"')
        elif block.kind == "paragraph":
            lines.append(".PP")
            lines.append(_inline(block.text))
        elif block.kind == "bullets":
            lines.extend(_bullet_list(block.items))
        elif block.kind == "code":
            lines.append(".PP")
            lines.append(".RS")
            lines.append(".nf")
            for code_line in block.text.split("\n"):
                lines.append(f"\\f(CW{escape_roff(code_line)}\\fR")
            lines.append(".fi")
            lines.append(".RE")
    return lines


def _related_roff(names: Iterable[str], registry: HelpRegistry, kind: str) -> list[str]:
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
        text = f"\\fB{escape_roff(label)}\\fR"
        if summary:
            text += f" \\- {_inline(summary)}"
        lines.append(".IP \\(bu 2")
        lines.append(text)
    return lines


def _footer(registry: HelpRegistry) -> str:
    version = getattr(registry, "version", "") or ""
    prog = getattr(registry, "prog", "qwan") or "qwan"
    return f"{prog} {version}".strip()


def _unknown_roff(query: str, registry: HelpRegistry, *, date: Optional[str]) -> str:
    lines = [
        _th_header("QWAN-UNKNOWN", "1", date, _footer(registry)),
        ".SH NAME",
        "qwan\\-unknown \\- unknown help target",
        ".SH DESCRIPTION",
        f"No command or topic named \\fB{escape_roff(query)}\\fR is registered.",
    ]
    suggestions = registry.suggest(query, limit=3)
    if suggestions:
        lines.append(".SH SUGGESTIONS")
        for item in suggestions:
            lines.append(".IP \\(bu 2")
            lines.append(f"\\fB{escape_roff(item)}\\fR")
    lines.append(".SH SEE ALSO")
    lines.append("\\fBqwan help\\fR(1)")
    return "\n".join(lines) + "\n"


def command_to_man(
    spec: CommandSpec,
    *,
    registry: Optional[HelpRegistry] = None,
    section: str = "1",
    date: Optional[str] = None,
    prog: Optional[str] = None,
    title: Optional[str] = None,
) -> str:
    """Render a command help entry as a man page."""
    reg = registry if registry is not None else get_default_registry()
    prog_name = prog or reg.prog
    page_title = title or f"QWAN-{slugify(spec.name)}"
    lines: list[str] = [
        _th_header(page_title, section, date, _footer(reg)),
        ".SH NAME",
        f"{escape_roff(f'{prog_name}-{spec.name}')} \\- {escape_roff(spec.summary)}",
        ".SH SYNOPSIS",
        ".B",
        escape_roff(spec.usage_line(prog_name)),
    ]
    if spec.aliases:
        for alias in spec.aliases:
            lines.append(".br")
            lines.append(
                escape_roff(f"{prog_name} {alias}") + " " + escape_roff("[OPTIONS]")
            )
    lines.append(".SH DESCRIPTION")
    if spec.deprecated:
        lines.append(".PP")
        lines.append(f"\\fBDeprecated:\\fR {_inline(spec.deprecated)}")
    lines.extend(_paragraphs(spec.description or spec.summary))
    if spec.plugin:
        lines.append(".PP")
        lines.append(f"\\fIPlugin:\\fR {escape_roff(spec.plugin)}")

    args_lines = _arguments_roff(spec.arguments)
    if args_lines:
        lines.append(".SH ARGUMENTS")
        lines.extend(args_lines)

    flag_lines = _flags_roff(spec.flags)
    if flag_lines:
        lines.append(".SH OPTIONS")
        lines.extend(flag_lines)

    for section_spec in spec.extra_sections:
        lines.extend(_section_blocks_roff(section_spec))

    if spec.examples:
        lines.append(".SH EXAMPLES")
        lines.extend(_examples_roff(spec.examples))

    if spec.related:
        lines.append('.SH "RELATED COMMANDS"')
        lines.extend(_related_roff(spec.related, reg, "command"))

    if spec.tips:
        lines.append(".SH TIPS")
        lines.extend(_bullet_list(spec.tips))

    lines.append(".SH SEE ALSO")
    see_also_items: list[str] = []
    for item in spec.see_also:
        see_also_items.append(escape_roff(item))
    if not see_also_items:
        see_also_items.append(escape_roff(f"{prog_name} help"))
    else:
        see_also_items.append(escape_roff(f"{prog_name} help"))
    lines.append(", ".join(see_also_items))
    lines.append(f"\\fB{escape_roff(prog_name)}\\fR(1)")
    return "\n".join(lines) + "\n"


def topic_to_man(
    topic: TopicSpec,
    *,
    registry: Optional[HelpRegistry] = None,
    section: str = "7",
    date: Optional[str] = None,
    prog: Optional[str] = None,
    title: Optional[str] = None,
) -> str:
    """Render a topic help entry as a man page."""
    reg = registry if registry is not None else get_default_registry()
    prog_name = prog or reg.prog
    page_title = title or f"QWAN-{slugify(topic.name)}"
    lines: list[str] = [
        _th_header(page_title, section, date, _footer(reg)),
        ".SH NAME",
        f"{escape_roff(f'{prog_name}-{topic.name}')} \\- {escape_roff(topic.title)}",
        ".SH SYNOPSIS",
        ".B",
        escape_roff(f"{prog_name} help {topic.name}"),
        ".SH DESCRIPTION",
    ]
    lines.extend(_paragraphs(topic.summary))
    if topic.aliases:
        lines.append(".PP")
        lines.append(
            "\\fIAliases:\\fR "
            + ", ".join(escape_roff(alias) for alias in topic.aliases)
        )
    if topic.plugin:
        lines.append(".PP")
        lines.append(f"\\fIPlugin:\\fR {escape_roff(topic.plugin)}")
    if topic.body:
        lines.extend(_body_blocks_roff(topic.body))
    for section_spec in topic.sections:
        lines.extend(_section_blocks_roff(section_spec))
    if topic.examples:
        lines.append(".SH EXAMPLES")
        lines.extend(_examples_roff(topic.examples))
    if topic.related_commands:
        lines.append('.SH "RELATED COMMANDS"')
        lines.extend(_related_roff(topic.related_commands, reg, "command"))
    if topic.related_topics:
        lines.append('.SH "RELATED TOPICS"')
        lines.extend(_related_roff(topic.related_topics, reg, "topic"))
    if topic.tips:
        lines.append(".SH TIPS")
        lines.extend(_bullet_list(topic.tips))
    lines.append(".SH SEE ALSO")
    see_also: list[str] = [escape_roff(item) for item in topic.see_also]
    see_also.append(escape_roff(f"{prog_name} help {topic.name}"))
    see_also.append(f"\\fB{escape_roff(prog_name)}\\fR(1)")
    lines.append(", ".join(dict.fromkeys(see_also)))
    return "\n".join(lines) + "\n"


def overview_to_man(
    registry: Optional[HelpRegistry] = None,
    *,
    date: Optional[str] = None,
    prog: Optional[str] = None,
    title: str = "QWAN",
) -> str:
    """Render the no-argument overview as ``qwan.1``."""
    from .overview import build_overview

    reg = registry if registry is not None else get_default_registry()
    prog_name = prog or reg.prog
    overview = build_overview(reg)
    lines: list[str] = [
        _th_header(title, "1", date, _footer(reg)),
        ".SH NAME",
        f"{escape_roff(prog_name)} \\- locally compiled neural retrieval and inference CLI",
        ".SH SYNOPSIS",
        ".nf",
    ]
    for usage in overview.usage_lines:
        lines.append(f"\\fB{escape_roff(usage)}\\fR")
    lines.extend([".fi", ".SH DESCRIPTION"])
    if overview.tagline:
        lines.extend(_paragraphs(overview.tagline))
    lines.extend(_paragraphs(overview.summary))
    if overview.version:
        lines.append(".PP")
        lines.append(f"\\fIVersion:\\fR {escape_roff(overview.version)}")

    lines.append(".SH COMMANDS")
    for group in overview.groups:
        lines.append(f'.SS "{escape_roff(group.name)}"')
        for spec in group.commands:
            lines.append(".TP")
            lines.append(f"\\fB{escape_roff(f'{prog_name} {spec.name}')}\\fR")
            lines.append(_inline(spec.summary))
            if spec.aliases:
                lines.append(".RS")
                lines.append(
                    "\\fIAliases:\\fR "
                    + ", ".join(
                        escape_roff(f"{prog_name} {alias}") for alias in spec.aliases
                    )
                )
                lines.append(".RE")

    lines.append(".SH TOPICS")
    for topic in overview.topics:
        lines.append(".TP")
        lines.append(f"\\fB{escape_roff(topic.name)}\\fR")
        lines.append(_inline(topic.summary))

    if overview.global_flags:
        lines.append('.SH "GLOBAL OPTIONS"')
        lines.extend(_flags_roff(overview.global_flags))

    if overview.quick_start:
        lines.append(".SH EXAMPLES")
        lines.extend(_examples_roff(overview.quick_start))

    if overview.tips:
        lines.append(".SH TIPS")
        lines.extend(_bullet_list(overview.tips))

    lines.append(".SH SEE ALSO")
    lines.append(
        ", ".join(
            [
                escape_roff(f"{prog_name} help"),
                escape_roff(f"{prog_name} help <command>"),
                escape_roff(f"{prog_name} help <topic>"),
            ]
        )
    )
    return "\n".join(lines) + "\n"


def man_page_name(
    target: Optional[Union[str, CommandSpec, TopicSpec]] = None,
    *,
    registry: Optional[HelpRegistry] = None,
) -> str:
    """Return the standard file name for a man-page export target."""
    reg = registry if registry is not None else get_default_registry()
    prog_slug = slugify(reg.prog)
    entry: Optional[Union[CommandSpec, TopicSpec]]
    if target is None or (isinstance(target, str) and not target.strip()):
        return f"{prog_slug}.1"
    if isinstance(target, CommandSpec):
        entry = target
    elif isinstance(target, TopicSpec):
        entry = target
    else:
        entry = reg.resolve(str(target))
    if entry is None:
        return f"{prog_slug}-{slugify(str(target))}.1"
    if isinstance(entry, CommandSpec):
        return f"{prog_slug}-{slugify(entry.name)}.1"
    return f"{prog_slug}-{slugify(entry.name)}.7"


def export_roff(
    target: Optional[Union[str, CommandSpec, TopicSpec]] = None,
    *,
    registry: Optional[HelpRegistry] = None,
    date: Optional[str] = None,
    section: Optional[str] = None,
    prog: Optional[str] = None,
) -> str:
    """Export a command, topic, or overview as roff man source."""
    reg = registry if registry is not None else get_default_registry()
    if target is None or (isinstance(target, str) and not target.strip()):
        return overview_to_man(reg, date=date, prog=prog)
    entry: Optional[Union[CommandSpec, TopicSpec]]
    if isinstance(target, (CommandSpec, TopicSpec)):
        entry = target
    else:
        entry = reg.resolve(str(target))
    if entry is None:
        return _unknown_roff(str(target).strip(), reg, date=date)
    if isinstance(entry, CommandSpec):
        return command_to_man(
            entry, registry=reg, section=section or "1", date=date, prog=prog
        )
    return topic_to_man(
        entry, registry=reg, section=section or "7", date=date, prog=prog
    )


# Friendly alias matching the requirement wording.
export_man = export_roff


def export_man_pages(
    registry: Optional[HelpRegistry] = None,
    *,
    date: Optional[str] = None,
) -> dict[str, str]:
    """Return a mapping of man-page file names to roff source for all entries."""
    reg = registry if registry is not None else get_default_registry()
    pages: dict[str, str] = {}
    pages[man_page_name(None, registry=reg)] = overview_to_man(reg, date=date)
    for spec in reg.commands():
        pages[man_page_name(spec, registry=reg)] = command_to_man(
            spec, registry=reg, section="1", date=date
        )
    for topic in reg.topics():
        pages[man_page_name(topic, registry=reg)] = topic_to_man(
            topic, registry=reg, section="7", date=date
        )
    return pages
