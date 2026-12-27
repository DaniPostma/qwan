"""Plain-text and Rich renderers for the QWAN Studio project wizard.

The renderers consume a :class:`~studio.views.wizard.handlers.WizardHandlers`
controller and never require Textual.  They power ``--plain``/non-TTY output
and give the Textual view a single source of truth for screen copy.
"""

from __future__ import annotations

import json
import textwrap
from typing import Any, Sequence, TextIO

from studio.onboarding.theme import OnboardingPalette, resolve_palette

from .diff import render_diff_preview
from .handlers import WizardHandlers
from .models import WIZARD_STEPS, WIZARD_STEP_TITLES
from .presets import list_presets as _list_presets
from .templates import list_templates as _list_templates

try:  # Rich is optional; every renderer has a plain fallback.
    from rich import box as _rich_box
    from rich.console import Console as _Console
    from rich.markup import escape as _rich_escape
    from rich.panel import Panel as _Panel
    from rich.table import Table as _Table
    from rich.text import Text as _RichText

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover - minimal host without Rich
    _rich_box = None
    _Console = None
    _rich_escape = None
    _Panel = None
    _Table = None
    _RichText = None
    RICH_AVAILABLE = False

WIDTH = 88


def _esc(value: Any) -> str:
    if _rich_escape is None:
        return str(value)
    return str(_rich_escape(str(value)))


def _rule(title: str = "", width: int = WIDTH, char: str = "─") -> str:
    limit = max(20, width)
    if not title:
        return char * limit
    label = f" {title} "
    remaining = max(0, limit - len(label))
    left = remaining // 2
    return char * left + label + char * (remaining - left)


def _wrap(text: str, width: int = WIDTH, indent: str = "") -> list[str]:
    lines: list[str] = []
    for paragraph in str(text).splitlines() or [""]:
        if not paragraph.strip():
            lines.append("")
            continue
        wrapped = textwrap.wrap(
            paragraph,
            width=max(20, width - len(indent)),
            break_long_words=False,
            break_on_hyphens=False,
        ) or [""]
        lines.extend(indent + line for line in wrapped)
    return lines


def _rail(handlers: WizardHandlers) -> list[str]:
    parts: list[str] = []
    for item in handlers.progress_items():
        marker = {"current": "[>]", "done": "[x]", "pending": "[ ]"}.get(item["status"], "[ ]")
        parts.append(f"{marker} {item['title']}")
    return ["  ".join(parts), _rule()]


def _rows(rows: Sequence[tuple[str, str]]) -> list[str]:
    if not rows:
        return []
    label_width = max(len(label) for label, _ in rows)
    lines: list[str] = []
    for label, value in rows:
        prefix = f"  {label.ljust(label_width)}  "
        wrapped = _wrap(str(value), width=max(24, WIDTH - len(prefix)), indent=" " * len(prefix))
        if not wrapped:
            lines.append(prefix.rstrip())
            continue
        first = wrapped[0][len(prefix):] if wrapped[0].startswith(prefix) else wrapped[0].strip()
        lines.append(prefix + first)
        lines.extend(wrapped[1:])
    return lines


def _template_plain(handlers: WizardHandlers) -> list[str]:
    lines = [
        "Choose a starting template. Each template scaffolds the right files and directories.",
        "",
    ]
    current = handlers.draft.template
    for template in _list_templates():
        spec = template.to_dict()
        marker = ">" if spec["id"] == current else " "
        lines.append(f" {marker} {spec['id']:<8} {spec['title']:<8} {spec['tagline']}")
        lines.append(f"          init: {spec['init_template']}  ·  dirs: {', '.join(spec['directories'])}")
        lines.append(f"          default preset: {spec['default_preset']}  ·  retrieval: {spec['retrieval_default']}")
        lines.extend(_wrap(spec["description"], WIDTH, indent="          "))
        lines.append("")
    return lines


def _details_plain(handlers: WizardHandlers) -> list[str]:
    draft = handlers.draft
    rows = [
        ("Project name", draft.name or "(required)"),
        ("Directory", handlers.adapter.resolved_directory(draft)),
        ("Template", draft.template),
        ("Model identifier", draft.effective_model_name()),
        ("Description", draft.description or "(optional)"),
        ("Dataset", draft.dataset or "data/train.bin"),
        ("Checkpoint", draft.checkpoint or "(none)"),
        ("Options", f"train={draft.include_train} git={draft.git} force={draft.force} dry_run={draft.dry_run}"),
    ]
    lines = ["Name the project and choose where it lives.", ""]
    lines.extend(_rows(rows))
    if handlers.field_errors:
        lines.append("")
        lines.append("FIX THESE FIELDS")
        for field, message in handlers.field_errors.items():
            lines.append(f"  ! {field}: {message}")
    return lines


def _preset_plain(handlers: WizardHandlers) -> list[str]:
    lines = [
        "Pick a preset. It fills the template and a schema-validated knob draft.",
        "",
    ]
    current = handlers.draft.preset_id
    for preset_obj in _list_presets():
        preset = preset_obj.to_dict()
        marker = ">" if preset["id"] == current else " "
        badge = f" [{preset['badge']}]" if preset.get("badge") else ""
        lines.append(
            f" {marker} {preset['id']:<16} {preset['name']}{badge}  "
            f"({preset['template']}, {len(preset.get('knobs', {}))} knobs)"
        )
        if preset.get("tagline"):
            lines.extend(_wrap(preset["tagline"], WIDTH, indent="      "))
    lines.append("")
    return lines


def _preview_plain(handlers: WizardHandlers) -> list[str]:
    preview = handlers.planned_preview()
    rows = [
        ("Project", preview.project_name),
        ("Directory", preview.directory),
        ("Template", f"{preview.template} ({preview.template_title})"),
        ("Init template", preview.init_template),
        ("Preset", f"{preview.preset_name} ({preview.preset_id})"),
        ("Directories", ", ".join(preview.directories)),
        ("Retrieval", f"RBNN {preview.retrieval_mode} · {preview.retrieval_backend}" if preview.retrieval_mode != "off" else "off"),
        ("Corpus", preview.corpus_path if preview.retrieval_mode != "off" else "(unused)"),
        ("Instant-train", "on" if preview.instant_train else "off"),
        ("Open in Studio", "on" if preview.open_in_studio else "off"),
        ("Files", ", ".join(preview.files)),
        ("Knob changes", f"{preview.changed_knobs} changed / {preview.total_knobs} reviewed"),
    ]
    lines = ["Review what the wizard will create.", ""]
    lines.extend(_rows(rows))
    if preview.warnings:
        lines.append("")
        for warning in preview.warnings:
            lines.extend(_wrap(f"warning: {warning}", WIDTH, indent="  "))
    lines.append("")
    lines.append(_rule("Knob diff"))
    lines.append(render_diff_preview(handlers.draft, changed_only=False).rstrip())
    if handlers.errors:
        lines.append("")
        for error in handlers.errors:
            lines.append(f"  ! {error}")
    return lines


def _ready_plain(handlers: WizardHandlers) -> list[str]:
    preview = handlers.planned_preview()
    outcome = handlers.outcome
    result = handlers.result
    lines = [_rule("Ready")]
    if outcome is not None:
        rows = [
            ("Project", outcome.project_name or preview.project_name),
            ("Directory", outcome.directory or preview.directory),
            ("Template", f"{preview.template} → {preview.init_template}"),
            ("Preset", f"{preview.preset_name} ({preview.preset_id})"),
            ("Retrieval", f"RBNN {preview.retrieval_mode} · {preview.retrieval_backend}" if preview.retrieval_mode != "off" else "off"),
            ("Instant-train", "on" if preview.instant_train else "off"),
            ("Knob changes", f"{preview.changed_knobs} changed"),
            ("qwan.json", handlers.qwan_json_path or "(dry run: not written)"),
            ("Created by", outcome.adapter),
        ]
        lines.append("")
        lines.extend(_rows(rows))
        if outcome.created_dirs:
            lines.append("")
            lines.append("DIRECTORIES")
            for rel in outcome.created_dirs:
                lines.append(f"  {rel}/")
        if outcome.files:
            lines.append("")
            lines.append("FILES")
            for item in outcome.files:
                lines.append(
                    f"  {item.get('action', 'create'):<9} {item.get('path', '')} ({item.get('size', '0')} B)"
                )
        for warning in outcome.warnings:
            lines.append(f"  warning: {warning}")
    if result is not None and result.messages:
        lines.append("")
        for message in result.messages:
            lines.extend(_wrap(message, WIDTH, indent="  "))
    actions = result.next_steps if result is not None else handlers.next_steps(outcome)
    if actions:
        lines.append("")
        lines.append(_rule("Next steps"))
        for index, action in enumerate(actions, 1):
            flag = "*" if action.primary else " "
            lines.append(f" {flag} {index}. {action.label}")
            lines.append(f"       {action.command}")
            if action.detail:
                lines.extend(_wrap(action.detail, WIDTH, indent="       "))
    lines.append("")
    lines.append("KEYS   Enter finish  ·  b back  ·  r reset  ·  q quit")
    return lines


def render_wizard_plain(
    handlers: WizardHandlers,
    screen: str | None = None,
    width: int = WIDTH,
) -> str:
    """Render one wizard screen (or the current screen) as plain text."""
    step = screen or handlers.step_id
    if step not in WIZARD_STEPS:
        step = handlers.step_id
    lines = [
        _rule(f"QWAN Studio · project wizard · {WIZARD_STEP_TITLES.get(step, step)}"),
        "",
    ]
    lines.extend(_rail(handlers))
    lines.append("")
    lines.extend(_wrap(handlers.step_description if screen is None else _description_for(step)))
    lines.append("")
    if step == "template":
        lines.extend(_template_plain(handlers))
    elif step == "details":
        lines.extend(_details_plain(handlers))
    elif step == "preset":
        lines.extend(_preset_plain(handlers))
    elif step == "preview":
        lines.extend(_preview_plain(handlers))
    elif step == "ready":
        lines.extend(_ready_plain(handlers))
    if step != "ready" and handlers.errors:
        lines.append("")
        for error in handlers.errors:
            lines.append(f"  ! {error}")
    lines.append("")
    if step != "ready":
        lines.append("KEYS   Enter next  ·  b back  ·  s skip with defaults  ·  q quit")
    return "\n".join(lines).rstrip() + "\n"


def _description_for(step: str) -> str:
    from .models import WIZARD_STEP_DESCRIPTIONS

    return WIZARD_STEP_DESCRIPTIONS.get(step, "")


def _rich_text(value: Any, style: str = ""):
    if _RichText is None:
        return str(value)
    return _RichText(str(value), style=style)


def render_wizard_rich(
    handlers: WizardHandlers,
    palette: OnboardingPalette | None = None,
    *,
    screen: str | None = None,
):
    """Render one wizard screen as a Rich renderable."""
    if not RICH_AVAILABLE:
        return render_wizard_plain(handlers, screen)
    palette = palette or resolve_palette()
    step = screen or handlers.step_id
    table = _Table(show_header=False, box=None, pad_edge=False)
    table.add_column("k", style=f"bold {palette.accent}", no_wrap=True)
    table.add_column("v", style=palette.text_primary)
    for line in render_wizard_plain(handlers, screen, width=WIDTH).splitlines():
        if ":" in line and not line.startswith(" "):
            key, _, value = line.partition(":")
            table.add_row(_esc(key), _esc(value))
        else:
            table.add_row("", _esc(line))
    title = f"[bold {palette.accent}]QWAN Studio · project wizard[/]"
    subtitle = f"[{palette.text_muted}]{_esc(WIZARD_STEP_TITLES.get(step, step))} · step {handlers.step_index + 1}/{handlers.total_steps}[/]"
    kwargs: dict[str, Any] = {
        "title": title,
        "subtitle": subtitle,
        "border_style": palette.border_accent,
    }
    if _rich_box is not None:
        kwargs["box"] = _rich_box.ROUNDED
    return _Panel(table, **kwargs)


def print_wizard_screen(
    handlers: WizardHandlers,
    *,
    screen: str | None = None,
    stream: TextIO | None = None,
    rich: bool = True,
    palette: OnboardingPalette | None = None,
) -> None:
    """Print one wizard screen, using Rich when available and requested."""
    if rich and RICH_AVAILABLE and _Console is not None:
        console = _Console(file=stream)
        console.print(render_wizard_rich(handlers, palette, screen=screen))
        return
    import sys

    target = stream or sys.stdout
    target.write(render_wizard_plain(handlers, screen))
    target.flush()


def wizard_to_json(handlers: WizardHandlers) -> str:
    """Serialize the handlers snapshot as pretty JSON."""
    return json.dumps(handlers.snapshot(), indent=2, sort_keys=True, default=str)


__all__ = [
    "RICH_AVAILABLE",
    "WIDTH",
    "print_wizard_screen",
    "render_wizard_plain",
    "render_wizard_rich",
    "wizard_to_json",
]
