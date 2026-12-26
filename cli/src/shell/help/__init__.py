"""QWAN shell help system package.

Public surface
--------------

Model
    :class:`CommandSpec`, :class:`TopicSpec`, :class:`FlagSpec`,
    :class:`PositionalSpec`, :class:`Example`, :class:`HelpSection`,
    :class:`HelpError`, plus :func:`flag`, :func:`argument`,
    :func:`example` and :func:`format_default`.

Registry and plugins
    :class:`HelpRegistry`, :class:`PluginHandle`, :class:`PluginRecord`,
    :func:`get_default_registry`, :func:`reset_default_registry`,
    :func:`register_command`, :func:`register_topic`,
    :func:`register_plugin`.

Overview and topics
    :class:`Overview`, :class:`CommandGroup`, :func:`build_overview`,
    :func:`builtin_topics`, :func:`builtin_commands`.

Rich renderer + plain fallback
    :class:`HelpTheme`, :data:`DEFAULT_THEME`, :func:`build_renderable`,
    :func:`render_to_string`, :func:`render_help`, :func:`print_help`,
    :func:`plain_help_text`.

Exporters
    Markdown (:func:`export_markdown`, :func:`export_all_markdown`),
    HTML (:func:`export_html`, :func:`export_all_html`),
    roff/man (:func:`export_roff`, :func:`export_man`,
    :func:`export_man_pages`, :func:`command_to_man`, :func:`topic_to_man`,
    :func:`overview_to_man`).

Suggestions
    :func:`did_you_mean`, :func:`suggest_targets`, :func:`suggest_flag`,
    :func:`format_did_you_mean`, :class:`Suggestion`.

Quick start::

    from shell.help import CommandSpec, flag, get_default_registry, print_help

    registry = get_default_registry()
    print_help("compile")
    print_help("qbin")
    print_help()  # overview

    spec = CommandSpec(
        name="deploy",
        summary="Deploy a bank locally.",
        flags=(flag("-o", "--out", value_type="path", default="out"),),
    )
    registry.register_command(spec)
    print_help("deploy")
"""

from __future__ import annotations

from typing import Any, Optional, Union

from .catalog import GLOBAL_FLAGS, builtin_commands, global_flags
from .export_html import (
    command_to_html,
    escape_html,
    export_all_html,
    export_html,
    overview_to_html,
    topic_to_html,
)
from .export_markdown import (
    arguments_table_markdown,
    command_to_markdown,
    export_all_markdown,
    export_markdown,
    flags_table_markdown,
    overview_to_markdown,
    topic_to_markdown,
)
from .export_roff import (
    command_to_man,
    escape_roff,
    export_man,
    export_man_pages,
    export_roff,
    man_page_name,
    overview_to_man,
    topic_to_man,
)
from .model import (
    CommandSpec,
    Example,
    FlagSpec,
    HelpError,
    HelpSection,
    PositionalSpec,
    TopicSpec,
    argument,
    example,
    flag,
    format_default,
)
from .overview import GROUP_ORDER, CommandGroup, Overview, build_overview
from .registry import (
    DEFAULT_VERSION,
    HelpRegistry,
    PluginHandle,
    PluginRecord,
    get_default_registry,
    register_command,
    register_plugin,
    register_topic,
    reset_default_registry,
)
from .renderer import (
    DEFAULT_THEME,
    RICH_AVAILABLE,
    HelpTheme,
    build_command_renderable,
    build_not_found_renderable,
    build_overview_renderable,
    build_renderable,
    build_topic_renderable,
    plain_help_text,
    print_help,
    render_help,
    render_to_string,
)
from .suggest import (
    Suggestion,
    did_you_mean,
    format_did_you_mean,
    levenshtein,
    similarity,
    suggest_flag,
    suggest_targets,
)
from .text import (
    DEFAULT_WIDTH,
    strip_ansi,
    terminal_width,
    visible_width,
    wrap_paragraphs,
    wrap_text,
)
from .topics import TOPIC_NAMES, builtin_topics

__version__ = DEFAULT_VERSION

_HelpTarget = Union[str, CommandSpec, TopicSpec, Overview, None]

_FORMAT_ALIASES = {
    "rich": "rich",
    "ansi": "rich",
    "plain": "plain",
    "text": "plain",
    "markdown": "markdown",
    "md": "markdown",
    "html": "html",
    "roff": "roff",
    "man": "roff",
    "manpage": "roff",
}


def export_help(
    target: _HelpTarget = None,
    *,
    fmt: str = "rich",
    registry: Optional[HelpRegistry] = None,
    width: Optional[int] = None,
    color: bool = True,
    theme: Optional[HelpTheme] = None,
) -> str:
    """Render help in the requested format.

    Supported ``fmt`` values: ``rich`` (ANSI or plain layout), ``plain``,
    ``markdown``/``md``, ``html``, and ``roff``/``man``/``manpage``.
    """
    key = str(fmt or "rich").strip().lower()
    if key not in _FORMAT_ALIASES:
        raise HelpError(
            f"unknown help format {fmt!r}; use rich, plain, markdown, html, or roff"
        )
    canonical = _FORMAT_ALIASES[key]
    if canonical == "rich":
        return render_to_string(
            target,
            registry=registry,
            width=width,
            color=color,
            theme=theme,
        )
    if canonical == "plain":
        return plain_help_text(target, registry=registry, width=width)
    if canonical == "markdown":
        return export_markdown(target, registry=registry, width=width)
    if canonical == "html":
        return export_html(target, registry=registry, width=width)
    return export_roff(target, registry=registry)


# Friendly alias for callers that prefer a verb matching the module name.
format_help = export_help

__all__ = [
    "__version__",
    "RICH_AVAILABLE",
    "DEFAULT_VERSION",
    "DEFAULT_THEME",
    "DEFAULT_WIDTH",
    "GROUP_ORDER",
    "TOPIC_NAMES",
    "GLOBAL_FLAGS",
    "HelpError",
    "Example",
    "FlagSpec",
    "PositionalSpec",
    "HelpSection",
    "CommandSpec",
    "TopicSpec",
    "flag",
    "argument",
    "example",
    "format_default",
    "Suggestion",
    "levenshtein",
    "similarity",
    "did_you_mean",
    "suggest_targets",
    "suggest_flag",
    "format_did_you_mean",
    "PluginRecord",
    "PluginHandle",
    "HelpRegistry",
    "get_default_registry",
    "reset_default_registry",
    "register_command",
    "register_topic",
    "register_plugin",
    "CommandGroup",
    "Overview",
    "build_overview",
    "builtin_commands",
    "builtin_topics",
    "global_flags",
    "HelpTheme",
    "build_command_renderable",
    "build_topic_renderable",
    "build_overview_renderable",
    "build_not_found_renderable",
    "build_renderable",
    "render_to_string",
    "render_help",
    "print_help",
    "plain_help_text",
    "command_to_markdown",
    "topic_to_markdown",
    "overview_to_markdown",
    "export_markdown",
    "export_all_markdown",
    "flags_table_markdown",
    "arguments_table_markdown",
    "escape_html",
    "command_to_html",
    "topic_to_html",
    "overview_to_html",
    "export_html",
    "export_all_html",
    "escape_roff",
    "command_to_man",
    "topic_to_man",
    "overview_to_man",
    "export_roff",
    "man_page_name",
    "export_man_pages",
    "strip_ansi",
    "terminal_width",
    "visible_width",
    "wrap_paragraphs",
    "wrap_text",
    "export_help",
    "format_help",
]
