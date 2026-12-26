"""Discoverability, catalog export, and completeness checks for the palette."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence

from .fuzzy import did_you_mean
from .models import GROUP_ORDER, PaletteCommand, PaletteEntry
from .render import format_keycap, format_discoverability_plain


@dataclass(frozen=True)
class CompletenessReport:
    """Coverage of shell/Studio actions by the palette catalog."""

    total: int
    palette_ids: tuple[str, ...]
    missing: tuple[str, ...]
    unbound: tuple[str, ...]
    destructive_without_confirm: tuple[str, ...]
    disabled_without_reason: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not (
            self.missing
            or self.destructive_without_confirm
            or self.disabled_without_reason
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "total": self.total,
            "missing": list(self.missing),
            "unbound": list(self.unbound),
            "destructive_without_confirm": list(self.destructive_without_confirm),
            "disabled_without_reason": list(self.disabled_without_reason),
        }


def command_catalog(
    controller: Any,
    *,
    include_disabled: bool = True,
) -> list[dict[str, Any]]:
    """Export palette commands using the shared §10.2 entry schema."""

    entries: list[PaletteEntry] = controller.model.all_entries()
    out: list[dict[str, Any]] = []
    for entry in entries:
        if not include_disabled and not entry.enabled:
            continue
        if entry.command is not None:
            schema = entry.command.to_schema()
        else:
            schema = {
                "id": entry.id,
                "title": entry.title,
                "group": entry.group_name,
                "description": entry.subtitle,
                "keys": list(entry.keys),
                "keywords": list(entry.keywords),
                "aliases": list(entry.aliases),
                "enabled": entry.enabled,
                "disabled_reason": entry.disabled_reason,
                "route": entry.route,
                "destructive": entry.destructive,
                "confirm": None,
                "arguments": [arg.to_dict() for arg in entry.arguments],
                "source": entry.source,
                "plugin": entry.plugin,
                "cli_hint": entry.cli_hint,
            }
        schema["group_rank"] = GROUP_ORDER.index(schema["group"]) if schema["group"] in GROUP_ORDER else len(GROUP_ORDER)
        out.append(schema)
    return out


def cli_parity_index(controller: Any) -> dict[str, str]:
    """Map command ids to documented CLI equivalents where one exists."""

    index: dict[str, str] = {}
    for entry in controller.model.all_entries():
        hint = entry.command.cli_hint if entry.command is not None else entry.cli_hint
        if hint:
            index[entry.id] = hint
    return index


def effective_keys(
    controller: Any,
    remaps: Optional[Mapping[str, Sequence[str]]] = None,
) -> dict[str, tuple[str, ...]]:
    """Return effective keys per command id, applying optional remaps."""

    mapping = {str(k): tuple(v) for k, v in (remaps or {}).items()}
    out: dict[str, tuple[str, ...]] = {}
    for entry in controller.model.all_entries():
        keys = mapping.get(entry.id, entry.keys)
        out[entry.id] = tuple(keys)
    return out


def binding_index(
    controller: Any,
    remaps: Optional[Mapping[str, Sequence[str]]] = None,
) -> dict[str, str]:
    """Map each effective key label to a command id (first wins)."""

    out: dict[str, str] = {}
    for command_id, keys in effective_keys(controller, remaps).items():
        for key in keys:
            out.setdefault(key, command_id)
    return out


def completeness_report(
    controller: Any,
    shell_actions: Optional[Iterable[str]] = None,
) -> CompletenessReport:
    """Check that shell actions are covered and command metadata is truthful."""

    entries = controller.model.all_entries()
    palette_ids = tuple(sorted({entry.id for entry in entries}))
    id_set = set(palette_ids)
    alias_set: set[str] = set()
    for entry in entries:
        alias_set.update(entry.aliases)
        if entry.command is not None:
            alias_set.update(entry.command.aliases)
    missing: list[str] = []
    if shell_actions is not None:
        for action_id in shell_actions:
            if action_id not in id_set and action_id not in alias_set:
                missing.append(str(action_id))
    unbound = tuple(
        entry.id for entry in entries if entry.enabled and not entry.keys
    )
    destructive_no_confirm = tuple(
        entry.id
        for entry in entries
        if entry.destructive
        and not (
            entry.command is not None and entry.command.confirm
        )
    )
    disabled_no_reason = tuple(
        entry.id
        for entry in entries
        if not entry.enabled and not entry.disabled_reason
    )
    return CompletenessReport(
        total=len(entries),
        palette_ids=palette_ids,
        missing=tuple(missing),
        unbound=unbound,
        destructive_without_confirm=destructive_no_confirm,
        disabled_without_reason=disabled_no_reason,
    )


def inline_tips(
    controller: Any,
    query: str = "",
    *,
    ascii_only: bool = False,
    limit: int = 3,
) -> list[str]:
    """Contextual discoverability tips for the footer/help line."""

    entries = controller.model.all_entries()
    tips: list[str] = []
    text = str(query).strip()
    if text:
        suggestions = did_you_mean(text, entries, limit=limit)
        for title in suggestions:
            tips.append(f'Did you mean "{title}"? Clear the query with Ctrl-U.')
        matches = controller.model.state.total_matches
        if matches == 0 and not suggestions:
            tips.append("Press Tab to change scope, or Esc to close.")
    else:
        enabled = [entry for entry in entries if entry.enabled]
        help_entries = [entry for entry in enabled if entry.group_name == "Help"]
        if help_entries:
            tips.append("Press Ctrl-K anywhere to reopen the palette; type ? in Help for shortcuts.")
        if any(entry.group_name == "Retrieval" for entry in enabled):
            tips.append("Start retrieval commands with 'retrieve' or 'index'; stations are under Retrieval.")
    tips.append(
        format_keycap("Ctrl-K", ascii_only)
        + " toggle · "
        + format_keycap(":", ascii_only)
        + " command mode · "
        + format_keycap("F1", ascii_only)
        + " help"
    )
    return tips[:limit]


def catalog_plain(
    controller: Any,
    *,
    width: int = 80,
    ascii_only: bool = False,
) -> str:
    """Plain command catalog for Help: Command reference."""

    return format_discoverability_plain(
        controller.model.all_entries(), width=width, ascii_only=ascii_only
    )


def group_counts(controller: Any) -> dict[str, int]:
    """Count entries per canonical group (including empty groups)."""

    counts = {name: 0 for name in GROUP_ORDER}
    for entry in controller.model.all_entries():
        counts[entry.group_name] = counts.get(entry.group_name, 0) + 1
    return counts


__all__ = [
    "CompletenessReport",
    "binding_index",
    "catalog_plain",
    "cli_parity_index",
    "command_catalog",
    "completeness_report",
    "effective_keys",
    "group_counts",
    "inline_tips",
]
