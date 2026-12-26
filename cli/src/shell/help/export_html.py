"""Standalone HTML export for QWAN shell help.

Produces dependency-free HTML5 documents with embedded CSS (no external
fonts, scripts, or network assets).  Every user-provided string is escaped
before markup is added, and inline backtick code spans are rendered safely.
"""

from __future__ import annotations

import html
import re
from typing import Optional, Union

from .model import (
    CommandSpec,
    Example,
    FlagSpec,
    HelpSection,
    PositionalSpec,
    TopicSpec,
)
from .registry import HelpRegistry, get_default_registry
from .text import parse_blocks

__all__ = [
    "escape_html",
    "command_to_html",
    "topic_to_html",
    "overview_to_html",
    "export_html",
    "export_all_html",
]

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


def escape_html(text: object) -> str:
    """Escape text for HTML element content and attribute values."""
    return html.escape(str(text if text is not None else ""), quote=True)


def _inline(text: object) -> str:
    """Escape *text*, then render inline code spans and bold spans."""
    escaped = escape_html(text)
    escaped = re.sub(
        r"`([^`]+)`",
        lambda match: f"<code>{match.group(1)}</code>",
        escaped,
    )
    escaped = _BOLD_RE.sub(r"<strong>\1</strong>", escaped)
    return escaped


def _id(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", str(value)).strip("-").lower()
    return cleaned or "section"


_CSS = """
:root {
  color-scheme: light dark;
  --bg: #f6f8fb;
  --panel: #ffffff;
  --panel-alt: #f0f4fa;
  --text: #172033;
  --muted: #5b677a;
  --border: #cfd8e6;
  --accent: #0d6f8f;
  --accent-soft: #e3f3f8;
  --code-bg: #eef2f8;
  --code-text: #12233a;
  --warn-bg: #fff4d6;
  --warn-border: #e0a800;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1320;
    --panel: #141c2c;
    --panel-alt: #1a2438;
    --text: #e6edf8;
    --muted: #9aa9bf;
    --border: #2d3b55;
    --accent: #5ad2f4;
    --accent-soft: #173447;
    --code-bg: #0f1828;
    --code-text: #d7e6ff;
    --warn-bg: #3a2c08;
    --warn-border: #c99a18;
  }
}
* { box-sizing: border-box; }
html { background: var(--bg); }
body {
  margin: 0;
  color: var(--text);
  background: var(--bg);
  font: 15px/1.6 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
}
main.help {
  margin: 0 auto;
  padding: 2rem 1rem 4rem;
  max-width: __MAX_WIDTH__;
}
.panel {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 1rem 1.25rem;
  margin: 0 0 1rem;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
}
.hero { border-color: var(--accent); }
.eyebrow {
  margin: 0 0 0.25rem;
  color: var(--accent);
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
h1 { margin: 0 0 0.4rem; font-size: 1.75rem; line-height: 1.25; }
h2 { margin: 0 0 0.6rem; font-size: 1.2rem; color: var(--accent); }
h3 { margin: 1rem 0 0.45rem; font-size: 1.02rem; }
p { margin: 0 0 0.7rem; }
p:last-child { margin-bottom: 0; }
.summary { font-size: 1.05rem; margin-bottom: 0.5rem; }
.muted { color: var(--muted); }
code, pre {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.9em;
}
code {
  background: var(--code-bg);
  color: var(--code-text);
  border-radius: 5px;
  padding: 0.08em 0.34em;
}
pre {
  margin: 0.4rem 0 0.8rem;
  padding: 0.8rem 0.95rem;
  overflow-x: auto;
  background: var(--code-bg);
  color: var(--code-text);
  border: 1px solid var(--border);
  border-radius: 10px;
  white-space: pre;
}
pre code { background: transparent; padding: 0; }
pre.usage { font-size: 1em; }
.table-wrap { overflow-x: auto; }
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.94rem;
}
th, td {
  text-align: left;
  vertical-align: top;
  padding: 0.5rem 0.6rem;
  border-bottom: 1px solid var(--border);
}
th {
  color: var(--accent);
  font-size: 0.82rem;
  letter-spacing: 0.03em;
  text-transform: uppercase;
}
tbody tr:nth-child(even) { background: var(--panel-alt); }
td.nowrap, th.nowrap { white-space: nowrap; }
ul, ol { margin: 0.35rem 0 0.7rem; padding-left: 1.35rem; }
li { margin: 0.2rem 0; }
.note {
  background: var(--warn-bg);
  border-left: 4px solid var(--warn-border);
  border-radius: 8px;
  padding: 0.6rem 0.85rem;
  margin: 0 0 0.8rem;
}
.meta { color: var(--muted); font-size: 0.9rem; margin: 0.2rem 0; }
.related-list { list-style: none; padding-left: 0; }
.related-list li { margin: 0.3rem 0; }
footer {
  margin-top: 1.25rem;
  color: var(--muted);
  font-size: 0.88rem;
  text-align: center;
}
a { color: var(--accent); }
hr { border: 0; border-top: 1px solid var(--border); margin: 2rem 0; }
@media (max-width: 640px) {
  body { font-size: 14px; }
  main.help { padding: 1rem 0.65rem 3rem; }
  .panel { padding: 0.85rem; border-radius: 12px; }
}
"""


def _page(title: str, body: str, *, width: Optional[int] = None) -> str:
    max_width = f"{int(width)}ch" if width else "76rem"
    css = _CSS.replace("__MAX_WIDTH__", max_width)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{escape_html(title)}</title>\n"
        f"<style>{css}</style>\n"
        "</head>\n"
        "<body>\n"
        '<main class="help">\n'
        f"{body}\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def _table_wrap(headers: list[str], rows: list[list[str]], *, nowrap_cols: tuple[int, ...] = ()) -> str:
    if not rows:
        return ""
    parts: list[str] = ['<div class="table-wrap">', "<table>", "<thead><tr>"]
    for index, header in enumerate(headers):
        cls = ' class="nowrap"' if index in nowrap_cols else ""
        parts.append(f"<th{cls}>{escape_html(header)}</th>")
    parts.append("</tr></thead>")
    parts.append("<tbody>")
    for row in rows:
        parts.append("<tr>")
        for index, cell in enumerate(row):
            cls = ' class="nowrap"' if index in nowrap_cols else ""
            parts.append(f"<td{cls}>{cell}</td>")
        parts.append("</tr>")
    parts.append("</tbody></table></div>")
    return "\n".join(parts)


def _arguments_table(arguments: tuple[PositionalSpec, ...]) -> str:
    visible = [item for item in arguments if not item.hidden]
    if not visible:
        return ""
    rows = [
        [
            f"<code>{escape_html(item.syntax)}</code>",
            f"<code>{escape_html(item.type_label)}</code>",
            escape_html(item.required_label),
            _inline(item.default_text),
            _inline(item.description_with_choices()),
        ]
        for item in visible
    ]
    return _table_wrap(
        ["Argument", "Type", "Required", "Default", "Description"],
        rows,
        nowrap_cols=(0, 1, 2),
    )


def _flags_table(flags: tuple[FlagSpec, ...]) -> str:
    visible = [item for item in flags if not item.hidden]
    if not visible:
        return ""
    rows = [
        [
            f"<code>{escape_html(item.display_name)}</code>",
            f"<code>{escape_html(item.type_label)}</code>",
            _inline(item.default_text),
            f"<code>{escape_html(item.env_display)}</code>",
            _inline(item.description_with_choices()),
        ]
        for item in visible
    ]
    return _table_wrap(
        ["Flag", "Type", "Default", "Env", "Description"],
        rows,
        nowrap_cols=(1,),
    )


def _section_html(section: HelpSection, heading_level: int = 2) -> str:
    tag = f"h{max(2, min(6, heading_level))}"
    parts: list[str] = []
    if section.body:
        parts.append(f"<p>{_inline(section.body)}</p>")
    if section.items:
        parts.append("<ul>")
        for item in section.items:
            parts.append(f"<li>{_inline(item)}</li>")
        parts.append("</ul>")
    if not parts:
        return ""
    return (
        '<section class="panel">\n'
        f"<{tag}>{escape_html(section.title)}</{tag}>\n"
        + "\n".join(parts)
        + "\n</section>"
    )


def _examples_html(examples: tuple[Example, ...]) -> str:
    parts: list[str] = []
    for item in examples:
        parts.append(
            '<pre class="example"><code>'
            + escape_html(item.shell_line)
            + "</code></pre>"
        )
        if item.description:
            parts.append(f'<p class="muted">{_inline(item.description)}</p>')
    return "\n".join(parts)


def _related_html(names: tuple[str, ...], registry: HelpRegistry, *, kind: str = "command") -> str:
    prog = registry.prog
    parts: list[str] = ['<ul class="related-list">']
    for name in names:
        if kind == "command":
            entry = registry.get_command(name)
            label = f"{prog} {entry.name}" if entry is not None else name
            summary = entry.summary if entry is not None else ""
        else:
            entry = registry.get_topic(name)
            label = entry.name if entry is not None else name
            summary = entry.summary if entry is not None else ""
        text = f"<code>{escape_html(label)}</code>"
        if summary:
            text += f" — {_inline(summary)}"
        parts.append(f"<li>{text}</li>")
    parts.append("</ul>")
    return "\n".join(parts)


def _list_html(items: tuple[str, ...]) -> str:
    return (
        "<ul>\n"
        + "\n".join(f"<li>{_inline(item)}</li>" for item in items)
        + "\n</ul>"
    )


def _command_fragment(
    spec: CommandSpec,
    registry: HelpRegistry,
    *,
    level: int = 1,
    include_title: bool = True,
) -> str:
    prog = registry.prog
    h1 = max(1, min(6, level))
    h2 = max(2, min(6, level + 1))
    parts: list[str] = ['<article class="command">']
    parts.append('<header class="hero panel">')
    parts.append('<p class="eyebrow">Command</p>')
    title_text = f"{prog} {spec.name}"
    if include_title:
        parts.append(f"<h{h1}><code>{escape_html(title_text)}</code></h{h1}>")
    else:
        parts.append(f'<p class="summary"><code>{escape_html(title_text)}</code></p>')
    parts.append(f'<p class="summary">{_inline(spec.summary)}</p>')
    if spec.deprecated:
        parts.append(
            f'<div class="note"><strong>Deprecated:</strong> {_inline(spec.deprecated)}</div>'
        )
    if spec.aliases:
        aliases = ", ".join(
            f"<code>{escape_html(f'{prog} {alias}')}</code>" for alias in spec.aliases
        )
        parts.append(f'<p class="meta">Aliases: {aliases}</p>')
    if spec.plugin:
        parts.append(
            f'<p class="meta">Plugin: <code>{escape_html(spec.plugin)}</code></p>'
        )
    parts.append("</header>")

    description = spec.description or spec.summary
    paragraphs = "".join(
        f"<p>{_inline(paragraph.strip())}</p>"
        for paragraph in description.split("\n\n")
        if paragraph.strip()
    )
    parts.append(
        '<section class="panel">\n'
        f"<h{h2}>Description</h{h2}>\n"
        f"{paragraphs}\n"
        "</section>"
    )

    parts.append(
        '<section class="panel">\n'
        f"<h{h2}>Usage</h{h2}>\n"
        f'<pre class="usage"><code>{escape_html(spec.usage_line(prog))}</code></pre>\n'
        "</section>"
    )

    args_table = _arguments_table(spec.arguments)
    if args_table:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>Arguments</h{h2}>\n"
            f"{args_table}\n"
            "</section>"
        )

    flags_table = _flags_table(spec.flags)
    if flags_table:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>Flags</h{h2}>\n"
            f"{flags_table}\n"
            "</section>"
        )

    for section in spec.extra_sections:
        parts.append(_section_html(section, h2))

    if spec.examples:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>Examples</h{h2}>\n"
            f"{_examples_html(spec.examples)}\n"
            "</section>"
        )

    if spec.related:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>Related Commands</h{h2}>\n"
            f"{_related_html(spec.related, registry, kind='command')}\n"
            "</section>"
        )

    if spec.tips:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>Tips</h{h2}>\n"
            f"{_list_html(spec.tips)}\n"
            "</section>"
        )

    if spec.see_also:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>See Also</h{h2}>\n"
            f"{_list_html(spec.see_also)}\n"
            "</section>"
        )

    parts.append("</article>")
    return "\n".join(parts)


def command_to_html(
    spec: CommandSpec,
    *,
    registry: Optional[HelpRegistry] = None,
    standalone: bool = True,
    title: Optional[str] = None,
    width: Optional[int] = None,
) -> str:
    reg = registry if registry is not None else get_default_registry()
    fragment = _command_fragment(spec, reg)
    if not standalone:
        return fragment
    page_title = title or f"{reg.prog} {spec.name} — help"
    return _page(page_title, fragment, width=width)


def _body_blocks_html(body: str, heading_level: int = 2) -> str:
    parts: list[str] = []
    for block in parse_blocks(body):
        if block.kind == "heading":
            lvl = max(2, min(6, heading_level + max(0, block.level - 1)))
            parts.append(f"<h{lvl}>{_inline(block.text)}</h{lvl}>")
        elif block.kind == "paragraph":
            parts.append(f"<p>{_inline(block.text)}</p>")
        elif block.kind == "bullets":
            parts.append("<ul>")
            for item in block.items:
                parts.append(f"<li>{_inline(item)}</li>")
            parts.append("</ul>")
        elif block.kind == "code":
            parts.append(f'<pre><code>{escape_html(block.text)}</code></pre>')
    return "\n".join(parts)


def _topic_fragment(
    topic: TopicSpec,
    registry: HelpRegistry,
    *,
    level: int = 1,
    include_title: bool = True,
) -> str:
    h1 = max(1, min(6, level))
    h2 = max(2, min(6, level + 1))
    parts: list[str] = ['<article class="topic">']
    parts.append('<header class="hero panel">')
    parts.append('<p class="eyebrow">Topic</p>')
    if include_title:
        parts.append(f"<h{h1}>{escape_html(topic.title)}</h{h1}>")
    parts.append(f'<p class="summary">{_inline(topic.summary)}</p>')
    meta = f"Topic: <code>{escape_html(topic.name)}</code>"
    if topic.aliases:
        aliases = ", ".join(f"<code>{escape_html(a)}</code>" for a in topic.aliases)
        meta += f" · Aliases: {aliases}"
    if topic.plugin:
        meta += f" · Plugin: <code>{escape_html(topic.plugin)}</code>"
    parts.append(f'<p class="meta">{meta}</p>')
    parts.append("</header>")

    if topic.body:
        parts.append(
            '<section class="panel">\n'
            + _body_blocks_html(topic.body, h2)
            + "\n</section>"
        )

    for section in topic.sections:
        parts.append(_section_html(section, h2))

    if topic.examples:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>Examples</h{h2}>\n"
            f"{_examples_html(topic.examples)}\n"
            "</section>"
        )

    if topic.related_commands:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>Related Commands</h{h2}>\n"
            f"{_related_html(topic.related_commands, registry, kind='command')}\n"
            "</section>"
        )

    if topic.related_topics:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>Related Topics</h{h2}>\n"
            f"{_related_html(topic.related_topics, registry, kind='topic')}\n"
            "</section>"
        )

    if topic.tips:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>Tips</h{h2}>\n"
            f"{_list_html(topic.tips)}\n"
            "</section>"
        )

    if topic.see_also:
        parts.append(
            '<section class="panel">\n'
            f"<h{h2}>See Also</h{h2}>\n"
            f"{_list_html(topic.see_also)}\n"
            "</section>"
        )

    parts.append("</article>")
    return "\n".join(parts)


def topic_to_html(
    topic: TopicSpec,
    *,
    registry: Optional[HelpRegistry] = None,
    standalone: bool = True,
    title: Optional[str] = None,
    width: Optional[int] = None,
) -> str:
    reg = registry if registry is not None else get_default_registry()
    fragment = _topic_fragment(topic, reg)
    if not standalone:
        return fragment
    page_title = title or f"{reg.prog} topic: {topic.name} — help"
    return _page(page_title, fragment, width=width)


def _overview_fragment(registry: HelpRegistry) -> str:
    from .overview import build_overview

    overview = build_overview(registry)
    parts: list[str] = []
    parts.append('<header class="hero panel">')
    parts.append('<p class="eyebrow">QWAN Command Line</p>')
    if overview.version:
        heading = (
            f"{escape_html(overview.prog)} "
            f'<span class="muted">v{escape_html(overview.version)}</span>'
        )
    else:
        heading = escape_html(overview.prog)
    parts.append(f"<h1>{heading}</h1>")
    if overview.tagline:
        parts.append(f'<p class="summary">{_inline(overview.tagline)}</p>')
    parts.append(f"<p>{_inline(overview.summary)}</p>")
    parts.append("</header>")

    parts.append(
        '<section class="panel">\n<h2>Usage</h2>\n<pre class="usage"><code>'
        + escape_html("\n".join(overview.usage_lines))
        + "</code></pre>\n</section>"
    )

    for group in overview.groups:
        rows = [
            [
                f"<code>{escape_html(f'{registry.prog} {spec.name}')}</code>",
                _inline(spec.summary),
            ]
            for spec in group.commands
        ]
        table = _table_wrap(["Command", "Summary"], rows)
        parts.append(
            '<section class="panel">\n'
            f"<h2>{escape_html(group.name)}</h2>\n"
            f"{table}\n"
            "</section>"
        )

    if overview.topics:
        rows = [
            [
                f"<code>{escape_html(topic.name)}</code>",
                _inline(topic.summary),
            ]
            for topic in overview.topics
        ]
        parts.append(
            '<section class="panel">\n<h2>Topics</h2>\n'
            + _table_wrap(["Topic", "Summary"], rows)
            + "\n</section>"
        )

    if overview.global_flags:
        parts.append(
            '<section class="panel">\n<h2>Global Options</h2>\n'
            + _flags_table(overview.global_flags)
            + "\n</section>"
        )

    if overview.quick_start:
        parts.append(
            '<section class="panel">\n<h2>Quick Start</h2>\n'
            + _examples_html(overview.quick_start)
            + "\n</section>"
        )

    if overview.tips:
        parts.append(
            '<section class="panel">\n<h2>Tips</h2>\n'
            + _list_html(overview.tips)
            + "\n</section>"
        )

    if overview.footer_hint:
        parts.append(f"<footer>{_inline(overview.footer_hint)}</footer>")
    return "\n".join(parts)


def overview_to_html(
    registry: Optional[HelpRegistry] = None,
    *,
    standalone: bool = True,
    title: Optional[str] = None,
    width: Optional[int] = None,
) -> str:
    reg = registry if registry is not None else get_default_registry()
    fragment = _overview_fragment(reg)
    if not standalone:
        return fragment
    page_title = title or "qwan help — QWAN CLI"
    return _page(page_title, fragment, width=width)


def export_html(
    target: Optional[Union[str, CommandSpec, TopicSpec]] = None,
    *,
    registry: Optional[HelpRegistry] = None,
    standalone: bool = True,
    title: Optional[str] = None,
    width: Optional[int] = None,
) -> str:
    """Export a command, topic, or overview as HTML."""
    reg = registry if registry is not None else get_default_registry()
    if target is None or (isinstance(target, str) and not target.strip()):
        return overview_to_html(
            reg, standalone=standalone, title=title, width=width
        )
    entry: Optional[Union[CommandSpec, TopicSpec]]
    if isinstance(target, (CommandSpec, TopicSpec)):
        entry = target
    else:
        entry = reg.resolve(str(target))
    if entry is None:
        query = str(target).strip()
        suggestions = reg.suggest(query, limit=3)
        items = "".join(f"<li><code>{escape_html(item)}</code></li>" for item in suggestions)
        body = (
            '<header class="hero panel"><p class="eyebrow">Help</p>'
            f"<h1>Unknown help target: <code>{escape_html(query)}</code></h1>"
            "<p>No command or topic with that name is registered.</p></header>"
        )
        if suggestions:
            body += (
                '<section class="panel"><h2>Did you mean</h2><ul>'
                + items
                + "</ul></section>"
            )
        body += (
            '<footer>Run <code>qwan help</code> for the overview.</footer>'
        )
        if not standalone:
            return body
        return _page(title or f"Unknown help target: {query}", body, width=width)
    if isinstance(entry, CommandSpec):
        return command_to_html(
            entry, registry=reg, standalone=standalone, title=title, width=width
        )
    return topic_to_html(
        entry, registry=reg, standalone=standalone, title=title, width=width
    )


def export_all_html(
    registry: Optional[HelpRegistry] = None,
    *,
    width: Optional[int] = None,
    title: str = "QWAN CLI Manual",
) -> str:
    """Export a single standalone HTML manual containing all help entries."""
    reg = registry if registry is not None else get_default_registry()
    parts: list[str] = [_overview_fragment(reg)]
    for spec in reg.commands():
        parts.append('<hr>')
        parts.append(_command_fragment(spec, reg, level=1, include_title=True))
    for topic in reg.topics():
        parts.append('<hr>')
        parts.append(_topic_fragment(topic, reg, level=1, include_title=True))
    return _page(title, "\n".join(parts), width=width)
