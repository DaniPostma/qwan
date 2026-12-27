"""Plain-text and Rich renderers for every onboarding screen.

These renderers never require Textual.  They power ``--plain``/non-TTY
fallbacks and give the Textual views a single source of truth for copy.
"""

from __future__ import annotations

import json
import sys
import textwrap
from typing import Any, Mapping, Sequence, TextIO

from .catalog import (
    DOCUMENTED_KNOB_TOTAL,
    catalog_stats,
    docs_links,
    retrieval_intro,
    why_1000_knobs,
)
from .models import STEP_TITLES, template_info
from .state import OnboardingStore
from .theme import OnboardingPalette, resolve_palette
from .workflow import OnboardingFlow

try:  # Rich is optional; every renderer has a plain fallback.
    from rich import box as rich_box
    from rich.console import Console, Group
    from rich.markup import escape as rich_escape
    from rich.padding import Padding
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    from rich.columns import Columns

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover - minimal host without Rich
    rich_box = None  # type: ignore[assignment]
    Console = None  # type: ignore[assignment]
    Group = None  # type: ignore[assignment]
    rich_escape = None  # type: ignore[assignment]
    Padding = None  # type: ignore[assignment]
    Panel = None  # type: ignore[assignment]
    Table = None  # type: ignore[assignment]
    Text = None  # type: ignore[assignment]
    Columns = None  # type: ignore[assignment]
    RICH_AVAILABLE = False

WIDTH = 88


def _esc(value: Any) -> str:
    if rich_escape is None:
        return str(value)
    return str(rich_escape(str(value)))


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


def _rule(title: str = "", width: int = WIDTH, char: str = "─") -> str:
    if not title:
        return char * min(width, WIDTH)
    label = f" {title} "
    remaining = max(0, min(width, WIDTH) - len(label))
    left = remaining // 2
    return char * left + label + char * (remaining - left)


def _step_rail_plain(flow: OnboardingFlow) -> list[str]:
    parts: list[str] = []
    for item in flow.progress_items():
        marker = {"done": "[x]", "current": "[>]", "visited": "[-]"}.get(item["status"], "[ ]")
        parts.append(f"{marker} {item['title']}")
    return ["  ".join(parts), _rule()]


def _label_value_lines(rows: Sequence[tuple[str, str]], width: int = WIDTH) -> list[str]:
    if not rows:
        return []
    label_width = max(len(label) for label, _ in rows)
    lines: list[str] = []
    for label, value in rows:
        prefix = f"  {label.ljust(label_width)}  "
        wrapped = _wrap(str(value), width=max(24, width - len(prefix)), indent=" " * len(prefix))
        if not wrapped:
            lines.append(prefix.rstrip())
        else:
            first = wrapped[0][len(prefix):] if wrapped[0].startswith(prefix) else wrapped[0].strip()
            lines.append(prefix + first)
            lines.extend(wrapped[1:])
    return lines


# ---------------------------------------------------------------------------
# Plain screens
# ---------------------------------------------------------------------------
def render_splash_plain(flow: OnboardingFlow, width: int = WIDTH) -> str:
    stats = catalog_stats()
    lines: list[str] = []
    lines.extend(_step_rail_plain(flow))
    lines.append("")
    lines.append("QWAN STUDIO  /  FIRST RUN")
    lines.append("Welcome to QWAN Studio")
    lines.append("")
    lines.extend(
        _wrap(
            "Go from zero to a working local project in one guided pass. "
            "You name the project, pick a wizard template and preset, review the "
            "handful of qwan.json knobs that matter, meet the RBNN neural retrieval "
            "network and instant-train, and land on a ready screen with an "
            "open-in-studio handoff.",
            width,
        )
    )
    lines.append("")
    lines.append("WHAT HAPPENS NEXT")
    lines.extend(
        [
            "  1. Project    name it, pick a template, choose directories",
            "  2. Preset     start from a curated model + retrieval + safety profile",
            "  3. Knobs      see every changed value beside its schema default",
            "  4. Retrieval  choose RBNN mode + instant-train, or skip with defaults",
            "  5. Ready      create files, write qwan.json, open in Studio",
        ]
    )
    lines.append("")
    lines.append(_rule("qwan.json · about 1,000 knobs, ~20 worth your attention"))
    lines.extend(
        _wrap(
            f"qwan.json is the complete typed description of a QWAN project "
            f"({stats['documented_section_total']} sections, about "
            f"{stats['documented_knob_total']} leaf knobs in the published schema; "
            f"the bundled schema snapshot declares {stats['bundled_schema_knobs']}). "
            "It covers identity, model shape, quantization, inference, retrieval, "
            "training, tools, privacy, personality, and more. You review only the "
            f"{stats['onboarding_knobs']} high-signal knobs; every other "
            "knob keeps its validated default until you need it.",
            width,
        )
    )
    lines.append("")
    lines.append(_rule("RBNN neural retrieval network · instant-train"))
    lines.extend(
        _wrap(
            "RBNN is QWAN's fully local neural retrieval network: it chunks your "
            "corpus, builds a hybrid lexical + dense index, reranks and cites "
            "results for chat, RAG, and agent projects. Instant-train is a fast "
            "local warm start (short schedule, LoRA adapters, fast deltas) so a "
            "new project becomes runnable quickly.",
            width,
        )
    )
    lines.append("")
    lines.extend(
        [
            "  Why so many knobs? One stable source of truth lets every command agree",
            "  on types, bounds, and defaults, while simple projects only touch a few.",
            "  Nothing is locked in: edit qwan.json or the studio settings later.",
        ]
    )
    lines.append("")
    lines.append("DOCS AND EXAMPLES")
    for link in docs_links():
        lines.append(f"  {link.path:<32} {link.description}")
    lines.append("")
    lines.append("EXAMPLES")
    lines.append("  qwan onboarding --list-presets")
    lines.append("  qwan onboarding --why-knobs")
    lines.append("  qwan onboarding --preset tiny-lab --set inference.decoding.temperature=0.5 --yes")
    lines.append("")
    if flow.store.is_dismissed and not flow.store.state.completed:
        lines.append("State: onboarding was previously skipped. You can start again or reset it.")
    elif flow.store.is_complete:
        lines.append("State: onboarding has been completed before. This run is a re-run; use --reset to clear it.")
    else:
        lines.append("State: first run. No onboarding profile is saved yet.")
    lines.append("")
    lines.append("KEYS   Enter begin  ·  ? why 1000 knobs  ·  s skip setup  ·  q quit")
    lines.append("       CLI: --skip, --why-knobs, --examples, --reset, --plain, --json")
    return "\n".join(lines).rstrip() + "\n"


def render_project_plain(flow: OnboardingFlow, width: int = WIDTH) -> str:
    draft = flow.draft
    lines: list[str] = []
    lines.extend(_step_rail_plain(flow))
    lines.append("")
    lines.append("PROJECT SETUP")
    lines.append("Name the project, choose a template, and choose where it lives.")
    lines.append("")
    rows = [
        ("Project name", draft.name or "(required)"),
        ("Directory", draft.directory or f"(default: ./{(draft.name or 'qwan-project').strip()})"),
        ("Template", draft.template),
        ("Model identifier", draft.model_name or f"(derived: {draft.effective_model_name()})"),
        ("Description", draft.description or "(optional)"),
        ("Dataset path", draft.dataset),
        ("Checkpoint path", draft.checkpoint or f"(default: out/{draft.name or 'qwan-project'}.ckpt)"),
        ("Include training plan", "yes" if draft.include_train else "no"),
        ("Initialize git", "yes" if draft.git else "no"),
        ("Overwrite generated files", "yes" if draft.force else "no"),
        ("Dry run", "yes" if draft.dry_run else "no"),
    ]
    lines.extend(_label_value_lines(rows, width))
    lines.append("")
    lines.append("Templates: " + ", ".join(("chat", "rag", "train", "agent", "custom")))
    info = template_info(draft.template)
    lines.extend(_wrap(f"{info['title']}: {info['description']}", width))
    lines.append("Directories created: " + ", ".join(info["directories"]))
    lines.append("Validation runs before moving forward; Back returns without writing.")
    if flow.errors:
        lines.append("")
        lines.append("FIX BEFORE CONTINUING")
        for error in flow.errors:
            lines.append(f"  ! {error}")
    lines.append("")
    lines.append("KEYS   Enter/Next validate  ·  Back  ·  Esc/Back  ·  q quit")
    return "\n".join(lines).rstrip() + "\n"


def render_preset_plain(flow: OnboardingFlow, width: int = WIDTH) -> str:
    lines: list[str] = []
    lines.extend(_step_rail_plain(flow))
    lines.append("")
    lines.append("STARTING POINT")
    lines.append("Pick a preset. It fills the project template and the knob draft; nothing is locked in.")
    lines.append("")
    for index, preset in enumerate(flow.catalog_presets(), 1):
        marker = "*" if preset.id == flow.draft.preset_id else " "
        badge = f" [{preset.badge}]" if preset.badge else ""
        lines.append(f" {marker} {index}. {preset.name}{badge}")
        lines.extend(_wrap(preset.tagline, width, indent="       "))
    selected = flow.preset
    lines.append("")
    lines.append(_rule(f"Selected: {selected.name}"))
    lines.extend(_wrap(selected.description, width))
    lines.append("")
    lines.append("HIGHLIGHTS")
    for highlight in selected.highlights:
        lines.append(f"  · {highlight}")
    lines.append("")
    lines.append(f"Template: {selected.template}    Audience: {selected.audience}")
    lines.append(f"Knobs carried by this preset: {len(selected.knobs)}")
    lines.append("")
    lines.append("Next: review changed knobs, or skip knob review and keep the preset as-is.")
    lines.append("Every value can be edited later in qwan.json or the studio settings view.")
    lines.append("")
    if flow.errors:
        lines.append("FIX BEFORE CONTINUING")
        for error in flow.errors:
            lines.append(f"  ! {error}")
        lines.append("")
    lines.append("KEYS   ↑/↓ select  ·  Enter continue  ·  ? why 1000 knobs  ·  s skip knob review")
    lines.append("       Back returns to project setup")
    return "\n".join(lines).rstrip() + "\n"


def render_knobs_plain(flow: OnboardingFlow, width: int = WIDTH, *, changed_only: bool = False) -> str:
    stats = catalog_stats()
    lines: list[str] = []
    lines.extend(_step_rail_plain(flow))
    lines.append("")
    lines.append("REVIEW qwan.json KNOBS")
    changed = flow.changed_knobs()
    total = len(flow.knob_changes(include_unchanged=True))
    lines.append(
        f"Preset: {flow.preset.name}  ·  {len(changed)} changed vs schema default  ·  "
        f"{total} reviewed  ·  ~{DOCUMENTED_KNOB_TOTAL} in the full schema"
    )
    lines.append(
        "Every reviewed value is written explicitly to qwan.json; all other schema knobs keep validated defaults."
    )
    lines.append("")
    for group, rows in flow.knob_groups(include_unchanged=not changed_only):
        lines.append(_rule(group))
        for change in rows:
            if changed_only and not change.changed:
                continue
            marker = "*" if change.changed else " "
            value = change.value_text
            if change.changed:
                lines.append(
                    f" {marker} {change.label:<26} {value:<18} (default: {change.default_text})"
                )
                lines.append(f"     {change.path}")
                if change.spec.why:
                    lines.extend(_wrap(change.spec.why, width, indent="     "))
            else:
                lines.append(f" {marker} {change.label:<26} {value:<18} {change.path}")
    if not total:
        lines.append("  (No preset knobs selected yet; choose a preset first.)")
    lines.append("")
    lines.append("Try in qwan.json: nesting follows the dotted path, e.g.")
    lines.append('  "inference": { "decoding": { "temperature": 0.7 } }')
    lines.append("")
    lines.append(f"Bundled schema snapshot: {stats['bundled_schema_knobs']} leaf knobs / "
                 f"{stats['bundled_schema_sections']} sections  ·  docs: docs/guides/config.md")
    if flow.errors:
        lines.append("")
        lines.append("FIX BEFORE CONTINUING")
        for error in flow.errors:
            lines.append(f"  ! {error}")
    lines.append("")
    lines.append("KEYS   ↑/↓ choose knob  ·  Enter edit  ·  t toggle  ·  r reset  ·  s skip review")
    lines.append("       ? why 1000 knobs  ·  Back to preset  ·  Next continues to retrieval intro")
    return "\n".join(lines).rstrip() + "\n"


def render_help_1000_plain(flow: OnboardingFlow | None = None, width: int = WIDTH) -> str:
    stats = catalog_stats()
    lines: list[str] = []
    lines.append(_rule("Why 1000 knobs? · qwan.json explained"))
    lines.extend(
        _wrap(
            f"QWAN documents about {stats['documented_knob_total']} typed knobs across "
            f"{stats['documented_section_total']} sections in qwan.json. The bundled "
            f"schema snapshot in this checkout declares {stats['bundled_schema_knobs']} "
            f"leaf knobs across {stats['bundled_schema_sections']} sections. "
            "Onboarding surfaces the small slice that shapes your project today.",
            width,
        )
    )
    for section in why_1000_knobs():
        lines.append("")
        lines.append(section.heading)
        lines.extend(_wrap(section.body, width))
        if section.example:
            for example_line in section.example.splitlines():
                lines.append(f"  | {example_line}")
    lines.append("")
    lines.append(_rule("Docs"))
    for link in docs_links():
        lines.append(f"  {link.path}")
        lines.extend(_wrap(link.description, width, indent="    "))
    lines.append("")
    lines.append(_rule("Example qwan.json (selected preset)"))
    example = flow.qwan_json_example() if flow is not None else ""
    if example:
        for line in example.splitlines():
            lines.append(f"  {line}")
    lines.append("")
    lines.append(_rule("Command examples"))
    lines.extend(
        [
            "  qwan onboarding --plain",
            "  qwan onboarding --preset tiny-lab --set inference.decoding.temperature=0.5 --yes",
            "  qwan onboarding --why-knobs",
            "  qwan onboarding --examples",
            "  qwan onboarding --skip",
            "  qwan onboarding --reset",
            "  qwan onboarding --status --json",
        ]
    )
    lines.append("")
    lines.append("Skip option: leave setup with 's' / --skip, skip knob review with")
    lines.append("'s' on the preset/knob screen / --skip-knobs, or skip retrieval with")
    lines.append("Enter / --retrieval off. Skipping never blocks project creation.")
    return "\n".join(lines).rstrip() + "\n"


def render_retrieval_plain(flow: OnboardingFlow, width: int = WIDTH) -> str:
    draft = flow.draft
    lines: list[str] = []
    lines.extend(_step_rail_plain(flow))
    lines.append("")
    lines.append("RBNN + INSTANT-TRAIN")
    lines.append(
        "The last two decisions before your project is created. Every choice is optional "
        "and can be changed later in qwan.json or Studio."
    )
    lines.append("")
    mode = draft.effective_retrieval_mode()
    rows = [
        ("Template", f"{draft.template} — {template_info(draft.template)['title']}"),
        ("Retrieval network", "off" if mode == "off" else f"RBNN · {mode}"),
        ("Index backend", draft.retrieval_backend or "builtin"),
        ("Corpus path", draft.corpus_path or "corpus"),
        ("Instant-train", "on · 1 epoch · max 64 steps · LoRA + fast deltas"
         if draft.instant_train else "off · full training defaults"),
    ]
    lines.extend(_label_value_lines(rows, width))
    lines.append("")
    for section in retrieval_intro():
        lines.append(_rule(section.heading))
        lines.extend(_wrap(section.body, width))
        if section.example:
            for example_line in section.example.splitlines():
                lines.append(f"  | {example_line}")
        lines.append("")
    if flow.errors:
        lines.append("FIX BEFORE CONTINUING")
        for error in flow.errors:
            lines.append(f"  ! {error}")
        lines.append("")
    lines.append("KEYS   r cycle retrieval mode  ·  b cycle backend  ·  i toggle instant-train")
    lines.append("       Enter create project with these choices  ·  s skip with defaults  ·  q quit")
    return "\n".join(lines).rstrip() + "\n"


def render_ready_plain(flow: OnboardingFlow, width: int = WIDTH) -> str:
    lines: list[str] = []
    lines.extend(_step_rail_plain(flow))
    lines.append("")
    outcome = flow.outcome
    result = flow.result
    if outcome is None:
        lines.append("READY TO GO")
        lines.append("Project has not been created yet. Go back to the retrieval intro and choose Enter.")
    elif not outcome.ok:
        lines.append("PROJECT CREATION FAILED")
        lines.extend(_wrap("The project was not created. Fix these issues and try again:", width))
        for error in outcome.errors:
            lines.append(f"  ! {error}")
        lines.append("")
        lines.append("Back returns to knob review; your draft is preserved.")
    else:
        title = "DRY RUN COMPLETE" if outcome.dry_run else "PROJECT READY"
        lines.append(title)
        if outcome.dry_run:
            lines.extend(_wrap("Dry run: nothing was written and onboarding state was not marked complete.", width))
        else:
            lines.extend(
                _wrap(
                    "The project scaffold and qwan.json are in place. "
                    "Onboarding completion and profile are saved; re-run any time with --rerun or reset with --reset.",
                    width,
                )
            )
        lines.append("")
        profile = result.profile if result is not None else flow.build_profile(outcome)
        rows = [
            ("Project", profile.project_name),
            ("Directory", outcome.directory),
            ("Template", profile.template),
            ("Preset", f"{profile.preset_name or flow.preset.name} ({profile.preset_id})"),
            ("Retrieval", f"RBNN · {profile.retrieval_mode}" if profile.retrieval_enabled and profile.retrieval_mode != "off" else "off"),
            ("Instant-train", "on" if profile.instant_train else "off"),
            ("Knob changes", f"{flow.changed_count()} changed"
             + (" · knob review skipped" if profile.skipped_review else "")),
            ("qwan.json", flow.qwan_json_path or "(dry run: not written)"),
            ("Created by", outcome.adapter),
            ("Files", f"{len(outcome.files)} planned/written"),
            ("Git", f"{outcome.git_status} {outcome.git_message}".strip()),
        ]
        lines.extend(_label_value_lines(rows, width))
        if outcome.files:
            lines.append("")
            lines.append("FILES")
            for item in outcome.files:
                lines.append(f"  {item.get('action', 'create'):<9} {item.get('path', '')} ({item.get('size', '0')} B)")
        if outcome.warnings:
            lines.append("")
            for warning in outcome.warnings:
                lines.append(f"  warning: {warning}")
        if result is not None:
            if result.messages:
                lines.append("")
                for message in result.messages:
                    lines.extend(_wrap(message, width))
            actions = result.next_steps
        else:
            actions = flow.build_next_steps(outcome)
        if actions:
            lines.append("")
            lines.append(_rule("Next steps · quick actions"))
            for index, action in enumerate(actions, 1):
                flag = "*" if action.primary else " "
                lines.append(f" {flag} {index}. {action.label}")
                lines.append(f"       {action.command}")
                if action.detail:
                    lines.extend(_wrap(action.detail, width, indent="       "))
        lines.append("")
        lines.append("KEYS   Enter finish  ·  c copy primary command  ·  r re-run/reset  ·  q quit")
    lines.append("")
    lines.append("Re-run / reset: qwan onboarding --rerun   ·   qwan onboarding --reset")
    return "\n".join(lines).rstrip() + "\n"


def render_status_plain(store: OnboardingStore, width: int = WIDTH) -> str:
    state = store.state
    lines: list[str] = []
    lines.append(_rule("QWAN onboarding status"))
    lines.append(f"Status: {state.status}")
    lines.append(f"State file: {store.paths.state_file}")
    lines.append(f"Marker: {store.paths.marker_file}")
    lines.append(f"Runs: {state.runs}")
    lines.append(f"Seen 'why 1000 knobs': {'yes' if state.seen_why_knobs else 'no'}")
    if state.completed_at:
        lines.append(f"Completed at: {state.completed_at:.0f}")
    if state.skipped_at:
        lines.append(f"Skipped at: {state.skipped_at:.0f}")
    profile = state.profile
    if profile.project_name or profile.knobs:
        lines.append("")
        lines.append("Profile")
        rows = [
            ("Project", profile.project_name or "(none)"),
            ("Directory", profile.project_directory or "(none)"),
            ("Preset", profile.preset_id),
            ("Template", profile.template),
            ("Retrieval", profile.retrieval_mode if profile.retrieval_enabled else "off"),
            ("Instant-train", "yes" if profile.instant_train else "no"),
            ("Knobs stored", str(len(profile.knobs))),
            ("Review skipped", "yes" if profile.skipped_review else "no"),
            ("qwan.json", profile.qwan_json_path or "(none)"),
        ]
        lines.extend(_label_value_lines(rows, width))
    if store.load_error:
        lines.append(f"Load warning: {store.load_error}")
    if store.save_error:
        lines.append(f"Save warning: {store.save_error}")
    return "\n".join(lines).rstrip() + "\n"


def render_examples_plain(flow: OnboardingFlow | None = None) -> str:
    lines = [_rule("Example qwan.json documents")]
    if flow is not None:
        lines.append(f"Preset: {flow.preset.id} ({flow.preset.name})")
        lines.append("")
        lines.extend("  " + line for line in flow.qwan_json_example().splitlines())
    else:
        from .catalog import preset_ids, qwan_json_example

        for preset_id in preset_ids():
            lines.append("")
            lines.append(f"-- {preset_id} --")
            lines.extend("  " + line for line in qwan_json_example(preset_id).splitlines())
    lines.append("")
    lines.append("Flat knob examples for --set:")
    lines.append("  --set model.architecture.num_layers=12")
    lines.append("  --set inference.decoding.temperature=0.4")
    lines.append("  --set tools.policy.allow_shell=false")
    lines.append("  --set project.behavior.offline_only=true")
    return "\n".join(lines).rstrip() + "\n"


def render_presets_plain() -> str:
    from .catalog import list_presets

    lines = [_rule("Onboarding presets")]
    for preset in list_presets():
        badge = f" [{preset.badge}]" if preset.badge else ""
        lines.append(f"{preset.id:<18} {preset.name}{badge}")
        lines.extend(_wrap(preset.tagline, WIDTH, indent="    "))
        lines.append(f"    template: {preset.template} · knobs: {len(preset.knobs)}")
    return "\n".join(lines).rstrip() + "\n"


def render_plain(flow: OnboardingFlow, screen: str | None = None, width: int = WIDTH) -> str:
    """Dispatch to the plain renderer for the active (or named) step."""
    step = screen or flow.step_id
    if step == "splash":
        return render_splash_plain(flow, width)
    if step == "project":
        return render_project_plain(flow, width)
    if step == "preset":
        return render_preset_plain(flow, width)
    if step == "knobs":
        return render_knobs_plain(flow, width)
    if step == "retrieval":
        return render_retrieval_plain(flow, width)
    if step == "ready":
        return render_ready_plain(flow, width)
    if step in ("help", "why", "why-knobs"):
        return render_help_1000_plain(flow, width)
    if step == "status":
        return render_status_plain(flow.store, width)
    if step == "examples":
        return render_examples_plain(flow)
    if step == "presets":
        return render_presets_plain()
    return render_splash_plain(flow, width)


# ---------------------------------------------------------------------------
# Rich renderables
# ---------------------------------------------------------------------------
def _rich_text(value: Any, style: str = "") -> Any:
    if not RICH_AVAILABLE:
        return str(value)
    return Text(str(value), style=style)


def rich_step_rail(flow: OnboardingFlow, palette: OnboardingPalette) -> Any:
    if not RICH_AVAILABLE:
        return "  ".join(item["title"] for item in flow.progress_items())
    rail = Text()
    for index, item in enumerate(flow.progress_items()):
        if index:
            rail.append("  ──  ", style=palette.style("border"))
        if item["status"] == "done":
            glyph = "●"
            style = palette.style("success")
        elif item["status"] == "current":
            glyph = "◉"
            style = f"bold {palette.style('accent')}"
        elif item["status"] == "visited":
            glyph = "○"
            style = palette.style("muted")
        else:
            glyph = "○"
            style = palette.style("subtle")
        rail.append(f"{glyph} ", style=style)
        rail.append(
            item["title"],
            style=style if item["status"] in ("done", "current") else palette.style("muted"),
        )
    return rail


def _rich_shell(
    flow: OnboardingFlow,
    palette: OnboardingPalette,
    body: Any,
    *,
    footer: str = "",
) -> Any:
    if not RICH_AVAILABLE:
        return body
    header = Text()
    header.append("QWAN STUDIO", style=f"bold {palette.style('accent')}")
    header.append("  /  ", style=palette.style("border"))
    header.append(flow.step_eyebrow, style=palette.style("muted"))
    header.append("  /  ", style=palette.style("border"))
    header.append(f"{flow.step_index + 1} of {flow.total_steps}", style=palette.style("muted"))
    title = Text()
    title.append(f"{flow.step_title}\n", style=f"bold {palette.style('text')}")
    title.append(flow.step_description, style=palette.style("muted"))
    parts: list[Any] = [
        header,
        Text(""),
        rich_step_rail(flow, palette),
        Text(""),
        title,
        Text(""),
        body,
    ]
    if flow.errors:
        error_text = Text()
        error_text.append("Fix before continuing\n", style=f"bold {palette.style('danger')}")
        for error in flow.errors:
            error_text.append(f"  ! {error}\n", style=palette.style("danger"))
        parts.extend([Text(""), error_text])
    if footer:
        parts.extend([Text(""), Text(footer, style=palette.style("muted"))])
    panel = Panel(
        Group(*parts),
        box=rich_box.ROUNDED if rich_box is not None else None,
        border_style=palette.style("border_accent"),
        padding=(1, 2),
        expand=True,
    )
    return panel


def _rich_kv_table(rows: Sequence[tuple[str, str]], palette: OnboardingPalette) -> Any:
    if not RICH_AVAILABLE:
        return "\n".join(f"{k}: {v}" for k, v in rows)
    table = Table.grid(padding=(0, 2))
    table.add_column(style=palette.style("muted"), no_wrap=True)
    table.add_column(style=palette.style("text"))
    for label, value in rows:
        table.add_row(label, str(value))
    return table


def render_splash_rich(flow: OnboardingFlow, palette: OnboardingPalette | None = None) -> Any:
    palette = palette or resolve_palette(env=getattr(flow, "env", None))
    if not RICH_AVAILABLE:
        return render_splash_plain(flow)
    stats = catalog_stats()
    intro = Text()
    intro.append("Welcome to ", style=palette.style("text"))
    intro.append("QWAN Studio", style=f"bold {palette.style('accent')}")
    intro.append(".\n", style=palette.style("text"))
    intro.append(
        "One guided pass from zero to a working local project: project → preset → knob review → retrieval → ready.",
        style=palette.style("muted"),
    )
    steps_table = Table.grid(padding=(0, 2))
    steps_table.add_column(style=f"bold {palette.style('accent')}", no_wrap=True)
    steps_table.add_column(style=palette.style("text"))
    steps_table.add_row("1  Project", "Name it, pick chat/rag/train/agent/custom, choose directories")
    steps_table.add_row("2  Preset", "Start from a curated model + retrieval + safety profile")
    steps_table.add_row("3  Knobs", "See every changed value beside its schema default")
    steps_table.add_row("4  Retrieval", "Choose RBNN neural retrieval + instant-train, or skip")
    steps_table.add_row("5  Ready", "Create files, write qwan.json, open in Studio")
    qwan_title = Text("qwan.json · about 1,000 knobs, ~20 worth your attention", style=f"bold {palette.style('info')}")
    qwan_body = Text(
        f"The complete typed description of a QWAN project — {stats['documented_section_total']} sections "
        f"and about {stats['documented_knob_total']} leaf knobs in the published schema "
        f"(the bundled snapshot declares {stats['bundled_schema_knobs']}). You review only "
        f"{stats['onboarding_knobs']} high-signal knobs here; the rest keep validated defaults until needed.\n",
        style=palette.style("text"),
    )
    qwan_body.append("Why so many? ", style=f"bold {palette.style('warning')}")
    qwan_body.append(
        "One stable source of truth keeps types, bounds, and defaults consistent across every command. "
        "Simple projects only touch a few; nothing is locked in.\n",
        style=palette.style("muted"),
    )
    qwan_body.append("RBNN + instant-train  ", style=f"bold {palette.style('accent')}")
    qwan_body.append(
        "RBNN is the local neural retrieval network (hybrid lexical + dense index, citations). "
        "Instant-train is a short local warm start with LoRA adapters and fast deltas.",
        style=palette.style("muted"),
    )
    docs = Text()
    for index, link in enumerate(docs_links()[:4]):
        if index:
            docs.append("  ·  ", style=palette.style("border"))
        docs.append(link.path, style=palette.style("info"))
    examples = Text()
    examples.append("qwan onboarding --why-knobs", style=palette.style("code"))
    examples.append("  ·  ", style=palette.style("border"))
    examples.append("qwan onboarding --examples", style=palette.style("code"))
    examples.append("  ·  ", style=palette.style("border"))
    examples.append("qwan onboarding --skip", style=palette.style("code"))
    state = flow.store.state
    if state.completed:
        state_line = Text("Prior onboarding complete — this is a re-run.", style=palette.style("info"))
    elif state.skipped:
        state_line = Text("Onboarding was previously skipped.", style=palette.style("warning"))
    else:
        state_line = Text("First run — no onboarding profile saved yet.", style=palette.style("muted"))
    body = Group(
        intro,
        Text(""),
        steps_table,
        Text(""),
        qwan_title,
        qwan_body,
        Text(""),
        docs,
        Text(""),
        examples,
        Text(""),
        state_line,
    )
    return _rich_shell(flow, palette, body, footer="Enter begin  ·  ? why 1000 knobs  ·  s skip setup  ·  q quit")


def render_project_rich(flow: OnboardingFlow, palette: OnboardingPalette | None = None) -> Any:
    palette = palette or resolve_palette(env=getattr(flow, "env", None))
    if not RICH_AVAILABLE:
        return render_project_plain(flow)
    draft = flow.draft
    rows = [
        ("Project name", draft.name or "(required)"),
        ("Directory", draft.directory or f"(default: ./{(draft.name or 'qwan-project').strip()})"),
        ("Template", draft.template),
        ("Model identifier", draft.model_name or f"(derived: {draft.effective_model_name()})"),
        ("Description", draft.description or "(optional)"),
        ("Dataset path", draft.dataset),
        ("Checkpoint path", draft.checkpoint or f"(default: out/{draft.name or 'qwan-project'}.ckpt)"),
        ("Include training", "yes" if draft.include_train else "no"),
        ("Initialize git", "yes" if draft.git else "no"),
        ("Overwrite files", "yes" if draft.force else "no"),
        ("Dry run", "yes" if draft.dry_run else "no"),
    ]
    info = template_info(draft.template)
    hint = Text(
        "Templates: chat · rag · train · agent · custom.\n"
        f"{info['title']}: {info['description']}\n"
        "Directories created: " + ", ".join(info["directories"]) + "\n"
        "Validation runs before Next; Back preserves your edits.",
        style=palette.style("muted"),
    )
    body = Group(_rich_kv_table(rows, palette), Text(""), hint)
    return _rich_shell(flow, palette, body, footer="Enter/Next validate  ·  Back  ·  q quit")


def render_preset_rich(flow: OnboardingFlow, palette: OnboardingPalette | None = None) -> Any:
    palette = palette or resolve_palette(env=getattr(flow, "env", None))
    if not RICH_AVAILABLE:
        return render_preset_plain(flow)
    table = Table.grid(padding=(0, 2))
    table.add_column(width=2, no_wrap=True)
    table.add_column(no_wrap=True)
    table.add_column(style=palette.style("muted"))
    for preset in flow.catalog_presets():
        selected = preset.id == flow.draft.preset_id
        marker = "◉" if selected else "○"
        marker_style = f"bold {palette.style('accent')}" if selected else palette.style("muted")
        name = Text(preset.name, style=f"bold {palette.style('text')}" if selected else palette.style("text"))
        if preset.badge:
            name.append(f"  {preset.badge}", style=palette.style("accent"))
        table.add_row(Text(marker, style=marker_style), name, preset.tagline)
    selected = flow.preset
    detail = Text()
    detail.append(f"{selected.name}\n", style=f"bold {palette.style('accent')}")
    detail.append(selected.description + "\n\n", style=palette.style("text"))
    for highlight in selected.highlights:
        detail.append(f"  · {highlight}\n", style=palette.style("muted"))
    detail.append(
        f"\nTemplate: {selected.template}   Audience: {selected.audience}\n",
        style=palette.style("muted"),
    )
    detail.append(
        f"Preset carries {len(selected.knobs)} knobs. Review them next, or skip knob review to keep the preset as-is.",
        style=palette.style("info"),
    )
    body = Group(table, Text(""), Panel(detail, box=rich_box.ROUNDED, border_style=palette.style("border_default"), padding=(0, 1)))
    return _rich_shell(flow, palette, body, footer="↑/↓ select  ·  Enter continue  ·  ? why knobs  ·  s skip knob review")


def render_knobs_rich(
    flow: OnboardingFlow,
    palette: OnboardingPalette | None = None,
    *,
    changed_only: bool = False,
) -> Any:
    palette = palette or resolve_palette(env=getattr(flow, "env", None))
    if not RICH_AVAILABLE:
        return render_knobs_plain(flow, changed_only=changed_only)
    stats = catalog_stats()
    changed = flow.changed_knobs()
    total = len(flow.knob_changes(include_unchanged=True))
    summary = Text()
    summary.append(f"{flow.preset.name}", style=f"bold {palette.style('accent')}")
    summary.append(
        f"   {len(changed)} changed vs default   ·   {total} reviewed   ·   "
        f"about {DOCUMENTED_KNOB_TOTAL} in the full schema",
        style=palette.style("muted"),
    )
    summary.append(
        "\nEvery reviewed value is written explicitly to qwan.json; the rest of the schema keeps defaults.",
        style=palette.style("muted"),
    )
    sections: list[Any] = [summary]
    for group, rows in flow.knob_groups(include_unchanged=not changed_only):
        filtered = [row for row in rows if not changed_only or row.changed]
        if not filtered:
            continue
        table = Table(
            box=None,
            show_header=True,
            header_style=f"bold {palette.style('muted')}",
            padding=(0, 1),
            expand=True,
        )
        table.add_column("", width=1)
        table.add_column("Knob", style=palette.style("text"), no_wrap=True)
        table.add_column("Value", style=f"bold {palette.style('accent')}", no_wrap=True)
        table.add_column("Default", style=palette.style("muted"), no_wrap=True)
        table.add_column("Path", style=palette.style("muted"))
        for change in filtered:
            marker = "●" if change.changed else "○"
            marker_style = palette.style("warning") if change.changed else palette.style("subtle")
            table.add_row(
                Text(marker, style=marker_style),
                change.label,
                change.value_text,
                change.default_text if change.changed else "",
                change.path,
            )
        sections.append(Text(""))
        sections.append(Text(group, style=f"bold {palette.style('info')}"))
        sections.append(table)
    sections.append(Text(""))
    sections.append(
        Text(
            f"Bundled schema snapshot: {stats['bundled_schema_knobs']} knobs / "
            f"{stats['bundled_schema_sections']} sections  ·  docs/guides/config.md",
            style=palette.style("muted"),
        )
    )
    return _rich_shell(
        flow,
        palette,
        Group(*sections),
        footer="↑/↓ select  ·  Enter edit  ·  t toggle  ·  r reset  ·  s skip review  ·  ? why knobs  ·  Next creates project",
    )


def render_help_rich(flow: OnboardingFlow | None = None, palette: OnboardingPalette | None = None) -> Any:
    palette = palette or resolve_palette(env=getattr(flow, "env", None))
    if not RICH_AVAILABLE:
        return render_help_1000_plain(flow)
    stats = catalog_stats()
    blocks: list[Any] = []
    title = Text("Why 1000 knobs?", style=f"bold {palette.style('accent')}")
    lead = Text(
        f"qwan.json documents about {stats['documented_knob_total']} typed knobs across "
        f"{stats['documented_section_total']} sections. The bundled schema snapshot declares "
        f"{stats['bundled_schema_knobs']} leaf knobs across {stats['bundled_schema_sections']} "
        f"sections. Onboarding surfaces {stats['onboarding_knobs']} that matter now.",
        style=palette.style("text"),
    )
    blocks.extend([title, lead])
    for section in why_1000_knobs():
        blocks.append(Text(""))
        blocks.append(Text(section.heading, style=f"bold {palette.style('info')}"))
        blocks.append(Text(section.body, style=palette.style("text")))
        if section.example:
            for line in section.example.splitlines():
                blocks.append(Text(f"  │ {line}", style=palette.style("code")))
    blocks.append(Text(""))
    blocks.append(Text("Docs", style=f"bold {palette.style('info')}"))
    for link in docs_links():
        row = Text()
        row.append(f"{link.path}", style=palette.style("info"))
        row.append(f"  {link.description}", style=palette.style("muted"))
        blocks.append(row)
    blocks.append(Text(""))
    blocks.append(Text("Example qwan.json (selected preset)", style=f"bold {palette.style('info')}"))
    example = flow.qwan_json_example() if flow is not None else ""
    for line in example.splitlines():
        blocks.append(Text(f"  {line}", style=palette.style("code")))
    blocks.append(Text(""))
    blocks.append(
        Text(
            "Skip: press s on the preset or knobs screen, or run 'qwan onboarding --skip' to leave setup. "
            "You can also keep the preset untouched with skip knob review.",
            style=palette.style("muted"),
        )
    )
    return Panel(
        Group(*blocks),
        title="qwan.json help",
        box=rich_box.ROUNDED if rich_box is not None else None,
        border_style=palette.style("border_accent"),
        padding=(1, 2),
        expand=True,
    )


def render_retrieval_rich(flow: OnboardingFlow, palette: OnboardingPalette | None = None) -> Any:
    palette = palette or resolve_palette(env=getattr(flow, "env", None))
    if not RICH_AVAILABLE:
        return render_retrieval_plain(flow)
    draft = flow.draft
    mode = draft.effective_retrieval_mode()
    rows = [
        ("Template", f"{draft.template} — {template_info(draft.template)['title']}"),
        ("Retrieval network", "off" if mode == "off" else f"RBNN · {mode}"),
        ("Index backend", draft.retrieval_backend or "builtin"),
        ("Corpus path", draft.corpus_path or "corpus"),
        ("Instant-train", "on · 1 epoch · max 64 steps · LoRA + fast deltas"
         if draft.instant_train else "off · full training defaults"),
    ]
    blocks: list[Any] = [
        Text(
            "The last two decisions before your project is created. Every choice is optional "
            "and can be changed later in qwan.json or Studio.",
            style=palette.style("muted"),
        ),
        Text(""),
        _rich_kv_table(rows, palette),
    ]
    for section in retrieval_intro():
        panel_body = Text(section.body, style=palette.style("text"))
        if section.example:
            panel_body.append("\n")
            for example_line in section.example.splitlines():
                panel_body.append("\n" + example_line, style=palette.style("code"))
        blocks.append(Text(""))
        blocks.append(
            Panel(
                panel_body,
                title=section.heading,
                title_align="left",
                box=rich_box.ROUNDED,
                border_style=palette.style("border_default"),
                padding=(0, 1),
            )
        )
    return _rich_shell(
        flow,
        palette,
        Group(*blocks),
        footer="r cycle retrieval  ·  b cycle backend  ·  i toggle instant-train  ·  Enter create  ·  s skip defaults  ·  q quit",
    )


def render_ready_rich(flow: OnboardingFlow, palette: OnboardingPalette | None = None) -> Any:
    palette = palette or resolve_palette(env=getattr(flow, "env", None))
    if not RICH_AVAILABLE:
        return render_ready_plain(flow)
    outcome = flow.outcome
    result = flow.result
    if outcome is None:
        body = Text("Project has not been created yet. Return to the retrieval intro and choose Enter.", style=palette.style("warning"))
        return _rich_shell(flow, palette, body)
    if not outcome.ok:
        body_lines = [Text("Project creation failed", style=f"bold {palette.style('danger')}")]
        for error in outcome.errors:
            body_lines.append(Text(f"  ! {error}", style=palette.style("danger")))
        body_lines.append(Text(""))
        body_lines.append(Text("Back returns to knob review; your draft is preserved.", style=palette.style("muted")))
        return _rich_shell(flow, palette, Group(*body_lines), footer="Back  ·  q quit")
    profile = result.profile if result is not None else flow.build_profile(outcome)
    heading = Text()
    if outcome.dry_run:
        heading.append("Dry run complete", style=f"bold {palette.style('warning')}")
        heading.append("  Nothing was written and onboarding state was not marked complete.", style=palette.style("muted"))
    else:
        heading.append("Project ready", style=f"bold {palette.style('success')}")
        heading.append(
            "  Scaffold and qwan.json are in place. Profile state is saved; re-run with --rerun or reset with --reset.",
            style=palette.style("muted"),
        )
    rows = [
        ("Project", profile.project_name),
        ("Directory", outcome.directory),
        ("Template", profile.template),
        ("Preset", f"{profile.preset_name or flow.preset.name} ({profile.preset_id})"),
        ("Retrieval", f"RBNN · {profile.retrieval_mode}" if profile.retrieval_enabled and profile.retrieval_mode != "off" else "off"),
        ("Instant-train", "on" if profile.instant_train else "off"),
        ("Knob changes", f"{flow.changed_count()} changed" + (" · review skipped" if profile.skipped_review else "")),
        ("qwan.json", flow.qwan_json_path or "(dry run: not written)"),
        ("Created by", outcome.adapter),
        ("Files", f"{len(outcome.files)} planned/written"),
        ("Git", f"{outcome.git_status} {outcome.git_message}".strip()),
    ]
    blocks: list[Any] = [heading, Text(""), _rich_kv_table(rows, palette)]
    if outcome.warnings:
        blocks.append(Text(""))
        for warning in outcome.warnings:
            blocks.append(Text(f"warning: {warning}", style=palette.style("warning")))
    actions = result.next_steps if result is not None else flow.build_next_steps(outcome)
    if actions:
        blocks.append(Text(""))
        blocks.append(Text("Next steps", style=f"bold {palette.style('info')}"))
        action_table = Table.grid(padding=(0, 2))
        action_table.add_column(width=2, no_wrap=True)
        action_table.add_column(no_wrap=True)
        action_table.add_column(style=palette.style("muted"))
        for index, action in enumerate(actions, 1):
            marker = "▸" if action.primary else "·"
            marker_style = palette.style("accent") if action.primary else palette.style("muted")
            action_table.add_row(
                Text(marker, style=marker_style),
                Text(action.label, style=f"bold {palette.style('text')}"),
                Text(action.command, style=palette.style("code")),
            )
            if action.detail:
                action_table.add_row("", "", Text(action.detail, style=palette.style("muted")))
        blocks.append(action_table)
    return _rich_shell(
        flow,
        palette,
        Group(*blocks),
        footer="Enter finish  ·  c copy primary command  ·  r re-run/reset  ·  q quit",
    )


def render_screen_rich(
    flow: OnboardingFlow,
    screen: str | None = None,
    *,
    palette: OnboardingPalette | None = None,
) -> Any:
    """Return a Rich renderable for the active or named screen."""
    step = screen or flow.step_id
    palette = palette or resolve_palette(env=getattr(flow, "env", None))
    if step == "splash":
        return render_splash_rich(flow, palette)
    if step == "project":
        return render_project_rich(flow, palette)
    if step == "preset":
        return render_preset_rich(flow, palette)
    if step == "knobs":
        return render_knobs_rich(flow, palette)
    if step == "retrieval":
        return render_retrieval_rich(flow, palette)
    if step == "ready":
        return render_ready_rich(flow, palette)
    if step in ("help", "why", "why-knobs"):
        return render_help_rich(flow, palette)
    return render_splash_rich(flow, palette)


def print_screen(
    flow: OnboardingFlow,
    screen: str | None = None,
    *,
    plain: bool = False,
    stream: TextIO | None = None,
    width: int | None = None,
    palette: OnboardingPalette | None = None,
) -> None:
    """Print one screen using Rich when available, otherwise plain text."""
    out = stream or sys.stdout
    step = screen or flow.step_id
    if step == "status":
        out.write(render_status_plain(flow.store, width or WIDTH))
        return
    if step == "examples":
        out.write(render_examples_plain(flow))
        return
    if step == "presets":
        out.write(render_presets_plain())
        return
    if plain or not RICH_AVAILABLE:
        out.write(render_plain(flow, screen, width or WIDTH))
        return
    palette = palette or resolve_palette(env=getattr(flow, "env", None), color=True)
    console = Console(
        file=out,
        width=width or WIDTH,
        highlight=False,
        emoji=False,
        soft_wrap=False,
        force_terminal=None,
        color_system="truecolor",
    )
    console.print(render_screen_rich(flow, screen, palette=palette))


__all__ = [
    "RICH_AVAILABLE",
    "print_screen",
    "render_examples_plain",
    "render_help_1000_plain",
    "render_help_rich",
    "render_knobs_plain",
    "render_knobs_rich",
    "render_plain",
    "render_preset_plain",
    "render_preset_rich",
    "render_presets_plain",
    "render_project_plain",
    "render_project_rich",
    "render_retrieval_plain",
    "render_retrieval_rich",
    "render_ready_plain",
    "render_ready_rich",
    "render_screen_rich",
    "render_splash_plain",
    "render_splash_rich",
    "render_status_plain",
    "rich_step_rail",
]
