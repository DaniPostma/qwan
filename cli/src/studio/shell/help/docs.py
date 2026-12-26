"""Local documentation link catalog for the Run 4 help system.

Every link is a relative local path under ``docs/`` (checked against the
repository tree at authoring time).  No external URLs, no hosted AI help.
"""

from __future__ import annotations

import os
from typing import Iterable, Optional, Sequence

from .models import DocsLink, HelpTopic
from .topics import find_topic

DOCS_LINKS: tuple[DocsLink, ...] = (
    DocsLink("Documentation index", "docs/index.md", description="Start page for all product docs."),
    DocsLink("Getting started", "docs/getting-started.md", commands=("qwan init", "qwan compile", "qwan studio")),
    DocsLink("Installation", "docs/installation.md", commands=("qwan install",), description="Local install and verification."),
    DocsLink("CLI reference", "docs/cli-reference.md", commands=("qwan help",), description="Commands, flags, env vars, exit codes."),
    DocsLink("API reference", "docs/api-reference.md", description="Runtime, compiler, and studio interfaces."),
    DocsLink("Architecture overview", "docs/architecture/overview.md"),
    DocsLink("FAQ", "docs/faq.md"),
    DocsLink("Migration guide", "docs/migration-guide.md"),
    DocsLink("Qbin v2 overview", "docs/qbin-v2-overview.md", commands=("qwan compile", "qwan inspect")),
    DocsLink("Projects guide", "docs/guides/projects.md", commands=("qwan init",)),
    DocsLink("Compiling guide", "docs/guides/compiling.md", commands=("qwan compile",)),
    DocsLink("Training guide", "docs/guides/training.md", commands=("qwan train",)),
    DocsLink("Chat and retrieval guide", "docs/guides/chat.md", commands=("qwan chat", "qwan studio")),
    DocsLink("Inspecting guide", "docs/guides/inspecting.md", commands=("qwan inspect",)),
    DocsLink("Serving guide", "docs/guides/serving.md", commands=("qwan serve",)),
    DocsLink("Benchmarking guide", "docs/guides/benchmarking.md", commands=("qwan bench",)),
    DocsLink("Plugins guide", "docs/guides/plugins.md"),
    DocsLink("Configuration guide", "docs/guides/config.md", commands=("qwan config",)),
    DocsLink("Publishing guide", "docs/guides/publishing.md", commands=("qwan pack",)),
    DocsLink("Troubleshooting guide", "docs/guides/troubleshooting.md", commands=("qwan doctor",)),
    DocsLink("Studio design spec", "docs/spec/studio-design.md", description="Normative Run 4 Studio surface and accessibility rules."),
    DocsLink("Keybindings spec", "docs/spec/cli-keybinds.md"),
    DocsLink("Theme spec", "docs/spec/cli-theme.md"),
    DocsLink("Layout spec", "docs/spec/cli-layout.md"),
    DocsLink("Output spec", "docs/spec/cli-output.md"),
    DocsLink("Command spec", "docs/spec/cli-commands.md"),
    DocsLink("Settings spec", "docs/spec/settings.md"),
    DocsLink("Installer spec", "docs/spec/installer-spec.md", commands=("qwan-studio",)),
    DocsLink("Dependency policy", "docs/DEPENDENCY.md"),
)

_BY_PATH = {link.path: link for link in DOCS_LINKS}


def all_docs_links() -> tuple[DocsLink, ...]:
    return DOCS_LINKS


def find_docs_link(query: str) -> Optional[DocsLink]:
    key = str(query or "").strip().lower()
    if not key:
        return None
    for link in DOCS_LINKS:
        if link.path.lower() == key or link.label.lower() == key:
            return link
    for link in DOCS_LINKS:
        if key in link.path.lower() or key in link.label.lower():
            return link
    return None


def docs_links_for_topic(topic: HelpTopic) -> tuple[DocsLink, ...]:
    if topic.docs:
        return topic.docs
    out: list[DocsLink] = []
    for topic_id in topic.related:
        related = find_topic(topic_id)
        if related is not None:
            out.extend(related.docs)
    # Dedupe by path while preserving order.
    seen: set[str] = set()
    unique: list[DocsLink] = []
    for link in out:
        if link.path in seen:
            continue
        seen.add(link.path)
        unique.append(link)
    return tuple(unique)


def resolve_docs_path(link: DocsLink | str, *, root: Optional[str] = None) -> str:
    """Resolve a local docs link to a filesystem path.

    The repository root is found by walking upward from *root* or the current
    directory looking for the ``docs/`` directory.  The returned path is
    absolute when a root is found, otherwise the relative path is preserved.
    """

    path = link.path if isinstance(link, DocsLink) else str(link or "")
    start = os.path.abspath(root or os.getcwd())
    current = start
    for _ in range(8):
        candidate = os.path.join(current, path)
        if os.path.exists(candidate) or os.path.isdir(os.path.join(current, "docs")):
            return os.path.abspath(candidate)
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return path


def docs_link_exists(link: DocsLink | str, *, root: Optional[str] = None) -> bool:
    path = link.path if isinstance(link, DocsLink) else str(link or "")
    if not path or path.startswith(("http://", "https://", "//")):
        return False
    return os.path.isfile(resolve_docs_path(path, root=root))


def docs_target_display(link: DocsLink) -> str:
    """Show the exact local path, plus a CLI hint when one exists."""

    target = resolve_docs_path(link)
    if link.commands:
        return f"{target}  (CLI: {link.commands[0]})"
    return target


def missing_local_links(root: Optional[str] = None) -> list[str]:
    """Return catalogued docs paths that do not exist under *root*."""

    return [link.path for link in DOCS_LINKS if not docs_link_exists(link, root=root)]


def docs_link_rows(links: Optional[Iterable[DocsLink]] = None, *, width: int = 72) -> list[str]:
    out: list[str] = []
    for link in links if links is not None else DOCS_LINKS:
        row = f"- {link.label} [{link.path}]"
        if link.commands:
            row += f" (CLI: {link.commands[0]})"
        out.append(row)
    return out


def import_path_check() -> dict[str, bool]:
    """Mapping of catalogued path -> local existence (used by docs browser)."""

    return {link.path: docs_link_exists(link) for link in DOCS_LINKS}


__all__ = [
    "DOCS_LINKS",
    "all_docs_links",
    "docs_link_exists",
    "docs_link_rows",
    "docs_links_for_topic",
    "docs_target_display",
    "find_docs_link",
    "import_path_check",
    "missing_local_links",
    "resolve_docs_path",
]
