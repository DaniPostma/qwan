"""Overview model built for the no-argument help page.

``qwan help`` (or ``qwan --help``) renders an overview of command groups,
conceptual topics, global options, and quick-start examples.  The structure is
computed once here so the Rich renderer and the Markdown/HTML/roff exporters
share exactly the same content.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import CommandSpec, Example, FlagSpec, TopicSpec, example

__all__ = [
    "CommandGroup",
    "Overview",
    "GROUP_ORDER",
    "build_overview",
]

GROUP_ORDER = (
    "Getting Started",
    "Build & Train",
    "Inspect & Query",
    "Models & Packages",
    "Runtime & Studio",
    "Configuration",
    "Plugins",
)

DEFAULT_GROUP = "Commands"
PLUGIN_GROUP = "Plugins"


@dataclass(frozen=True)
class CommandGroup:
    """A titled group of commands in the overview."""

    name: str
    commands: tuple[CommandSpec, ...] = ()

    @property
    def count(self) -> int:
        return len(self.commands)


@dataclass(frozen=True)
class Overview:
    """Structured no-argument help content."""

    prog: str
    version: str
    tagline: str
    summary: str
    usage_lines: tuple[str, ...]
    groups: tuple[CommandGroup, ...]
    topics: tuple[TopicSpec, ...]
    global_flags: tuple[FlagSpec, ...]
    quick_start: tuple[Example, ...]
    tips: tuple[str, ...]
    footer_hint: str = ""

    @property
    def command_count(self) -> int:
        return sum(group.count for group in self.groups)

    @property
    def topic_count(self) -> int:
        return len(self.topics)


def _effective_group(spec) -> str:
    group = spec.group or DEFAULT_GROUP
    if spec.plugin and group == DEFAULT_GROUP:
        return PLUGIN_GROUP
    return group


def _sort_group(name: str) -> tuple[int, str]:
    try:
        index = GROUP_ORDER.index(name)
    except ValueError:
        index = len(GROUP_ORDER)
    return index, name.casefold()


def build_overview(
    registry,
    *,
    include_hidden: bool = False,
    include_all: bool = True,
) -> Overview:
    """Build the overview from a :class:`~shell.help.registry.HelpRegistry`."""
    prog = getattr(registry, "prog", "qwan") or "qwan"
    version = getattr(registry, "version", "") or ""
    tagline = getattr(registry, "tagline", "") or ""

    commands = registry.commands(include_hidden=include_hidden)
    grouped: dict[str, list] = {}
    for spec in commands:
        effective = _effective_group(spec)
        if not include_all and effective == PLUGIN_GROUP and spec.plugin:
            continue
        grouped.setdefault(effective, []).append(spec)

    groups: list[CommandGroup] = []
    for name in sorted(grouped, key=_sort_group):
        items = sorted(
            grouped[name],
            key=lambda spec: (spec.order, spec.name.casefold(), spec.name),
        )
        groups.append(CommandGroup(name=name, commands=tuple(items)))

    topics = registry.topics(include_hidden=include_hidden)

    global_flags = tuple(getattr(registry, "global_flags", ()))

    summary = (
        "QWAN command line: scaffold projects, compile declarative model specs, "
        "train locally, inspect qbin v2 banks, and query through the local runtime."
    )
    usage_lines = (
        f"{prog} <command> [options]",
        f"{prog} help [command|topic]",
        f"{prog} help --topics",
        f"{prog} --version",
    )
    quick_start = (
        example(f"{prog} init", "Scaffold a local project and starter model spec."),
        example(
            f"{prog} compile model.qms --out model.qbin",
            "Compile a model spec into a qbin v2 bank.",
        ),
        example(
            f"{prog} inspect model model.qbin",
            "Inspect model metadata and graph information.",
        ),
        example(
            f"{prog} chat --model model.qbin",
            "Start a local query session against the bank.",
        ),
        example(
            f"{prog} help <command|topic>",
            "Read a full command page or conceptual guide.",
        ),
    )
    tips = (
        "Use `qwan help <command>` for flags, defaults, environment variables and examples.",
        "Use `qwan help <topic>` (for example `qwan help qbin`) for conceptual guides.",
        "Unknown targets get did-you-mean suggestions; flags follow the same convention.",
        "Plain output and `--no-color` are available for logs, scripts and CI.",
    )
    footer_hint = (
        f"Run `{prog} help <command|topic>` for details or "
        f"`{prog} help --topics` to browse topics."
    )
    return Overview(
        prog=prog,
        version=version,
        tagline=tagline,
        summary=summary,
        usage_lines=tuple(usage_lines),
        groups=tuple(groups),
        topics=tuple(topics),
        global_flags=global_flags,
        quick_start=tuple(quick_start),
        tips=tuple(tips),
        footer_hint=footer_hint,
    )
