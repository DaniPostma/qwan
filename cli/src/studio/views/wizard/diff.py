"""Knob diff preview and override helpers for the project wizard.

The wizard previews only the knobs surfaced by the schema catalogue, marking
which values differ from schema defaults.  Every entry is typed through the
same :mod:`studio.onboarding` catalogue used by first-run onboarding, so the
diff in Studio matches the diff in the CLI.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from studio.onboarding.catalog import (
    get_knob_specs,
    grouped_paths,
    knob_ordered_paths,
)
from studio.onboarding.models import (
    KnobChange,
    KnobValidationError,
    diff_knobs,
)

from .models import DiffEntry, WizardDraft, diff_entry_from_change

__version__ = "1.0.0"


def wizard_knob_paths(*, include_advanced: bool = True) -> list[str]:
    return knob_ordered_paths(include_advanced=include_advanced)


def _to_entries(changes: Sequence[KnobChange]) -> list[DiffEntry]:
    return [diff_entry_from_change(change) for change in changes]


def compute_diff(
    draft: WizardDraft,
    *,
    include_unchanged: bool = True,
    include_advanced: bool = True,
) -> list[DiffEntry]:
    """Return the wizard knob diff for ``draft`` against schema defaults."""
    specs = get_knob_specs()
    paths = knob_ordered_paths(include_advanced=include_advanced)
    changes = diff_knobs(draft.knobs, specs, paths)
    entries = _to_entries(changes)
    if include_unchanged:
        return entries
    return [entry for entry in entries if entry.changed]


def changed_entries(draft: WizardDraft) -> list[DiffEntry]:
    return compute_diff(draft, include_unchanged=False)


def diff_counts(draft: WizardDraft) -> dict[str, int]:
    entries = compute_diff(draft, include_unchanged=True)
    changed = sum(1 for entry in entries if entry.changed)
    return {
        "total": len(entries),
        "changed": changed,
        "unchanged": len(entries) - changed,
    }


def group_entries(
    entries: Sequence[DiffEntry],
) -> list[tuple[str, list[DiffEntry]]]:
    """Group diff entries by their catalogue group in display order."""
    order: list[str] = []
    by_group: dict[str, list[DiffEntry]] = {}
    for entry in entries:
        if entry.group not in by_group:
            by_group[entry.group] = []
            order.append(entry.group)
        by_group[entry.group].append(entry)
    # Prefer the catalogue's canonical group order when possible.
    canonical = [group for group, _ in grouped_paths([entry.path for entry in entries])]
    ordered_groups = [group for group in canonical if group in by_group]
    for group in order:
        if group not in ordered_groups:
            ordered_groups.append(group)
    return [(group, by_group[group]) for group in ordered_groups]


def _marker_and_value(entry: DiffEntry) -> str:
    marker = "*" if entry.changed else " "
    value = entry.value_text()
    if entry.changed:
        return f" {marker} {entry.label:<26} {value:<20} (default: {entry.default_text()})"
    return f" {marker} {entry.label:<26} {value:<20} {entry.path}"


def render_diff_preview(
    draft: WizardDraft,
    *,
    changed_only: bool = False,
    width: int = 88,
) -> str:
    """Render a plain-text preview of the wizard's knob diff."""
    entries = compute_diff(draft, include_unchanged=not changed_only)
    counts = diff_counts(draft)
    lines = [
        "KNOB DIFF PREVIEW",
        (
            f"Preset: {draft.preset_id}  ·  {counts['changed']} changed vs schema default  ·  "
            f"{counts['total']} reviewed"
        ),
        "Changed values (*) are written explicitly to qwan.json; all other knobs keep validated defaults.",
        "",
    ]
    if not entries:
        lines.append("  (No reviewer knobs selected.)")
    for group, rows in group_entries(entries):
        lines.append(f"── {group} " + "─" * max(4, width - len(group) - 4))
        for entry in rows:
            lines.append(_marker_and_value(entry))
            if entry.changed and entry.path:
                lines.append(f"     {entry.path}")
                if entry.why:
                    lines.append(f"     {entry.why}")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def diff_to_dict(entries: Iterable[DiffEntry]) -> list[dict[str, Any]]:
    return [entry.to_dict() for entry in entries]


def apply_knob_overrides(
    draft: WizardDraft,
    overrides: Mapping[str, Any],
) -> list[str]:
    """Apply flat ``PATH -> raw value`` overrides to ``draft.knobs``.

    Values are resolved through the catalogue, coerced, and validated.  Raises
    :class:`studio.onboarding.models.KnobValidationError` on the first bad
    entry, leaving earlier valid overrides applied.
    """
    specs = get_knob_specs()
    applied: list[str] = []
    for raw_path, raw_value in overrides.items():
        path = _resolve_catalog_path(raw_path, specs)
        spec = specs[path]
        value = spec.coerce(raw_value)
        issues = spec.validate(value)
        if issues:
            raise KnobValidationError(path, issues)
        draft.knobs[path] = value
        draft.skipped_review = False
        applied.append(path)
    return applied


def _resolve_catalog_path(raw_path: str, specs: Mapping[str, Any]) -> str:
    path = (raw_path or "").strip()
    if path in specs:
        return path
    # Accept section aliases documented in the schema metadata.
    aliases = {
        "sparsity": "sparsity_moe",
        "spec-decode": "spec_decode",
        "early-exit": "early_exit",
        "batching": "batching_scheduler",
        "reasoning": "reasoning_latent",
        "scraping": "scraping_fetch_parse",
        "index": "retrieval_index",
        "studio": "studio_ui",
        "keys": "security_signing",
        "privacy": "telemetry_privacy",
        "updates": "updates_install",
    }
    head, sep, tail = path.partition(".")
    if sep and head in aliases:
        candidate = aliases[head] + "." + tail
        if candidate in specs:
            return candidate
    raise KnobValidationError(raw_path, ["unknown knob"])


__all__ = [
    "apply_knob_overrides",
    "changed_entries",
    "compute_diff",
    "diff_counts",
    "diff_to_dict",
    "group_entries",
    "render_diff_preview",
    "wizard_knob_paths",
]
